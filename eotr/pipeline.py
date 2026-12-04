"""Daily pipeline: new transcript -> fact-check -> plan -> images, clips, captions
-> pack in Drive -> scheduled posts -> publish when due."""
from __future__ import annotations

import datetime as dt
import json
import logging
import shutil
from pathlib import Path
from zoneinfo import ZoneInfo

from . import audiogram, captions, editorial, factcheck, hosting, render
from .config import ROOT, have, load_config
from .llm import Gemini
from .transcript import Transcript, date_from_filename, parse

log = logging.getLogger(__name__)
STATE = ROOT / "state" / "episodes"
OUT = ROOT / "out"


# ---------------------------------------------------------------------------
# Building a pack

def episode_labels(t: Transcript) -> dict:
    d = t.date
    return {"title": t.title, "spotify_url": t.spotify_url,
            "date_short": d.strftime("%a %-d %b").upper(), "date_long": d.strftime("%-d %b %Y"),
            "day": d.isoformat()}


def build_pack(t: Transcript, cfg: dict, out_dir: Path, audio: Path | None = None,
               plan_override: dict | None = None, fc_override: dict | None = None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    llm = Gemini(cfg["llm"]["models"])
    ep = episode_labels(t)

    fc = fc_override or factcheck.run(t, llm)
    (out_dir / "factcheck.md").write_text(factcheck.to_markdown(fc), encoding="utf-8")

    if plan_override:
        sents, _ = editorial.numbered(t)
        plan = editorial._sanitise(dict(plan_override), sents, cfg)
        plan["sentences"] = sents
        plan.setdefault("source", "override")
    else:
        plan = editorial.build_plan(t, fc, llm, cfg)
    for st in plan["stories"]:
        try:
            st["press"] = factcheck.press_headline(st, fc)
        except Exception as e:  # never let this optional card break the pack
            log.warning("No press headline for story %s: %s", st.get("id"), e)
            st["press"] = None
    caps = captions.build(plan, ep, cfg)
    (out_dir / "captions.md").write_text(captions.to_markdown(caps, plan), encoding="utf-8")

    files = render.render_all(plan, ep, out_dir, cfg["show"]["host"])

    clips = {}
    reel_stories = sorted({s.get("story", 1) for s in cfg["schedule"] if s["kind"] == "reel"})
    if audio:
        for sid in reel_stories:
            if sid > len(plan["stories"]):
                continue
            st = plan["stories"][sid - 1]
            mp4 = out_dir / f"story{sid}_audiogram.mp4"
            try:
                info = audiogram.make(audio, files[f"audiogram_bg_{sid}"], t.text, st["clip_text"], mp4)
                clips[sid] = {"file": mp4.name, **info}
                files[f"reel_{sid}"] = mp4
            except Exception as e:  # keep the rest of the pack
                log.exception("Audiogram %s failed: %s", sid, e)
    # the "magazine type clip": headline card as a short video with Justin's voice on that story
    for sid in sorted({headline_story(plan["stories"], s, cfg) for s in cfg["schedule"] if s["kind"] == "headline"}):
        bg = files.get(f"headline_bg_{sid}")
        if not bg:
            continue
        st = plan["stories"][sid - 1]
        mp4 = out_dir / f"story{sid}_headline_video.mp4"
        try:
            info = audiogram.headline_video(audio, bg, t.text, st.get("quote") or st["clip_text"], mp4)
            clips[f"headline_{sid}"] = {"file": mp4.name, **info}
            files[f"headline_video_{sid}"] = mp4
        except Exception as e:
            log.exception("Headline video %s failed: %s", sid, e)
    for k in list(files):
        if k.startswith(("audiogram_bg_", "headline_bg_")):
            files.pop(k).unlink(missing_ok=True)

    posts = plan_posts(plan, caps, files, cfg)
    gate(posts, plan, caps, fc, llm, cfg)

    pack = {"day": ep["day"], "title": t.title, "spotify_url": t.spotify_url, "plan_source": plan.get("source"),
            "factcheck_status": fc.get("status"), "factcheck_problems": factcheck.problems(fc),
            "stories": [{k: v for k, v in s.items() if k not in ("seats_chart",)} for s in plan["stories"]],
            "clips": clips, "posts": posts,
            "files": {k: Path(v).name for k, v in files.items()}}
    (out_dir / "pack.json").write_text(json.dumps(pack, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "README.md").write_text(pack_readme(pack, cfg), encoding="utf-8")
    return pack


def _slot_story(slot: dict, n: int) -> int:
    sid = slot.get("story") or 1
    return min(sid, n) if slot["kind"] == "headline" else sid


def headline_story(stories: list[dict], slot: dict, cfg: dict) -> int:
    """Story for the headline slot: the configured one if a real news headline was found
    for it, else another story that has one (preferring stories without their own reel)."""
    sid = _slot_story(slot, len(stories))
    if stories[sid - 1].get("press"):
        return sid
    reels = {x.get("story") for x in cfg["schedule"] if x["kind"] == "reel"}
    with_press = [s["id"] for s in stories if s.get("press")]
    others = [i for i in with_press if i not in reels]
    return (others or with_press or [sid])[0]


def plan_posts(plan: dict, caps: dict, files: dict, cfg: dict) -> list[dict]:
    posts = []
    n = len(plan["stories"])
    for slot in cfg["schedule"]:
        kind, sid = slot["kind"], slot.get("story")
        if kind == "headline":
            sid = headline_story(plan["stories"], slot, cfg)
        if sid and sid > n:
            continue
        if kind == "carousel":
            pid = "carousel"
            assets = sorted(Path(v).name for k, v in files.items() if k.startswith("carousel_"))
            cap = caps["carousel"]
        elif kind == "reel":
            pid = f"reel_{sid}"
            if f"reel_{sid}" in files:
                assets = [Path(files[f"reel_{sid}"]).name]
            else:  # no audio: fall back to the vertical card as an image post
                kind, assets = "story_card", [Path(files[f"card_{sid}"]).name]
            cap = caps[f"reel_{sid}"]
        elif kind == "quote":
            pid, assets, cap = f"quote_{sid}", [Path(files[f"quote_{sid}"]).name], caps[f"quote_{sid}"]
        elif kind == "headline":
            if f"headline_video_{sid}" in files:  # short video of the headline card
                kind, pid, cap = "video", f"headline_{sid}", caps[f"headline_{sid}"]
                assets = [Path(files[f"headline_video_{sid}"]).name]
            elif f"headline_{sid}" in files:
                pid, assets, cap = f"headline_{sid}", [Path(files[f"headline_{sid}"]).name], caps[f"headline_{sid}"]
            else:  # no matching news headline found: use the quote card instead
                kind, pid, assets, cap = "quote", f"quote_{sid}", [Path(files[f"quote_{sid}"]).name], caps[f"quote_{sid}"]
            if any(x["id"] == pid for x in posts):
                continue
        elif kind == "story_card":
            pid, assets, cap = f"card_{sid}", [Path(files[f"card_{sid}"]).name], caps[f"card_{sid}"]
        else:
            continue
        plats = {}
        for p in slot["platforms"]:
            pc = cfg["platforms"].get(p, {})
            if not pc.get("enabled"):
                plats[p] = {"status": "disabled"}
            elif p in ("youtube", "tiktok") and kind not in ("reel", "video"):
                plats[p] = {"status": "skipped", "reason": "video only"}
            else:
                plats[p] = {"status": "pending", "attempts": 0}
        posts.append({"id": pid, "kind": kind, "story": sid, "time": slot["time"], "assets": assets,
                      "caption": cap, "platforms": plats})
    return posts


def gate(posts: list[dict], plan: dict, caps: dict, fc: dict, llm: Gemini, cfg: dict) -> None:
    required = cfg["factcheck"]["required"]
    items = {}
    for p in posts:
        s = plan["stories"][p["story"] - 1] if p["story"] else None
        text = " | ".join(v for v in p["caption"].values())
        if s:
            text += f" | headline: {s['headline']} | dek: {s['dek']}"
            text += f" | audio clip: {s['clip_text']}" if p["kind"] == "reel" else f" | quote: {s['quote']}"
            if p["kind"] in ("headline", "video") and s.get("press"):
                text += f" | news headline shown (from {s['press']['outlet']}): {s['press']['title']}"
        else:
            text += " | " + " | ".join(f"{x['headline']} {x['dek']}" for x in plan["stories"])
        items[p["id"]] = text
    verdicts = editorial.review(items, fc, llm) if llm.available else \
        {k: {"hold": None, "reason": "fact-check unavailable"} for k in items}
    for p in posts:
        v = verdicts.get(p["id"], {"hold": None, "reason": "no review"})
        hold = v["hold"] or (v["hold"] is None and required)
        p["review"] = v
        if hold:
            for st in p["platforms"].values():
                if st["status"] == "pending":
                    st.update(status="held", reason=v["reason"] or "fact-check")


def pack_readme(pack: dict, cfg: dict) -> str:
    lines = [f"# {pack['title']} · {pack['day']}", "",
             f"Episode: {pack.get('spotify_url') or cfg['show']['spotify_show_url']}", "",
             "## Today's posts", "",
             f"Times are {cfg['show']['timezone']}. \"held\" posts were not published automatically "
             "because of the fact-check; post them by hand after a look, or skip them.", "",
             "| Time | Post | Files | Instagram | Facebook | YouTube | TikTok |", "|---|---|---|---|---|---|---|"]
    for p in pack["posts"]:
        st = lambda k: p["platforms"].get(k, {}).get("status", "-")
        lines.append(f"| {p['time']} | {p['id']} ({p['kind']}) | {', '.join(p['assets'])} | "
                     f"{st('instagram')} | {st('facebook')} | {st('youtube')} | {st('tiktok')} |")
    lines += ["", "## Fact-check", ""]
    if pack["factcheck_status"] != "ok":
        lines.append("The fact-check could not run today. See factcheck.md.")
    elif pack["factcheck_problems"]:
        for c in pack["factcheck_problems"]:
            lines.append(f"- {c['verdict'].upper()}: {c['claim']} -> {c['correction']}")
    else:
        lines.append("No problems found.")
    lines += ["", "Captions for every platform are in captions.md. Full fact-check in factcheck.md.", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Scheduling and state

def schedule(pack: dict, cfg: dict, now: dt.datetime) -> None:
    """Gives each post an absolute due time (UTC). Slots already past today are
    moved to the next free hour, keeping their order."""
    tz = ZoneInfo(cfg["show"]["timezone"])
    local_now = now.astimezone(tz)
    day = local_now.date()
    def slot(p):
        hh, mm = (int(x) for x in p["time"].split(":"))
        return dt.datetime(day.year, day.month, day.day, hh, mm, tzinfo=tz).astimezone(dt.timezone.utc)
    nxt = now + dt.timedelta(minutes=5)
    # slots already missed are caught up first, reels before anything else
    late = sorted((p for p in pack["posts"] if slot(p) < nxt), key=lambda p: (p.get("kind") != "reel", p["time"]))
    ontime = sorted((p for p in pack["posts"] if slot(p) >= nxt), key=lambda p: p["time"])
    for p in late + ontime:
        due = max(slot(p), nxt)
        p["due_utc"] = due.isoformat()
        nxt = due + dt.timedelta(minutes=60)


def state_path(day: str) -> Path:
    return STATE / f"{day}.json"


def load_states() -> list[dict]:
    STATE.mkdir(parents=True, exist_ok=True)
    return [json.loads(p.read_text()) for p in sorted(STATE.glob("*.json"))]


def save_state(pack: dict) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    state_path(pack["day"]).write_text(json.dumps(pack, indent=2, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------------------
# Daily run on GitHub Actions

def process_new(cfg: dict, now: dt.datetime) -> list[str]:
    from .audio import from_drive, from_rss
    from .drive import Drive
    if not have("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"):
        log.warning("Google Drive secrets missing; nothing to process")
        return []
    drive = Drive()
    folder = cfg["drive"]["scripts_folder_id"]
    start = dt.date.fromisoformat(str(cfg["start_date"]))
    done = {s["day"] for s in load_states()}
    processed = []
    found = drive.list_children(folder, "name contains 'transcript'")
    log.info("Drive: %d transcript files in the scripts folder; already done: %s", len(found), sorted(done) or "none")
    for f in found:
        d = date_from_filename(f["name"])
        if not d or d < start or d.isoformat() in done:
            if d and d < start:
                log.info("Skipping %s (before start_date %s)", f["name"], start)
            continue
        log.info("New transcript: %s", f["name"])
        raw = drive.download(f["id"]).decode("utf-8", errors="replace")
        t = parse(raw, f["name"], cfg["show"]["host"])
        out_dir = OUT / t.date.isoformat()
        work = out_dir / ".work"
        work.mkdir(parents=True, exist_ok=True)
        audio = from_drive(drive, folder, t.date, work) or from_rss(t.date, t.title, work, cfg.get("rss_feed_url"))
        local_hour = now.astimezone(ZoneInfo(cfg["show"]["timezone"])).hour
        if not audio and (now.date() - t.date).days < 1 and local_hour < 20:
            # Reels are the priority: wait for the episode audio (RSS can lag the
            # transcript) and try again next run, instead of building reels without it.
            log.warning("No episode audio yet for %s; waiting for it (retry next run)", t.date)
            shutil.rmtree(work, ignore_errors=True)
            continue
        if not audio:
            log.warning("No episode audio found; reels fall back to image cards")
        pack = build_pack(t, cfg, out_dir, audio)
        shutil.rmtree(work, ignore_errors=True)
        # the pack is posted only if it is fresh (not a backlog episode)
        fresh = (now.date() - t.date).days <= 1
        post_from = dt.date.fromisoformat(str(cfg.get("post_from_date") or cfg["start_date"]))
        if not fresh or t.date < post_from:
            for p in pack["posts"]:
                for st in p["platforms"].values():
                    if st["status"] == "pending":
                        st.update(status="skipped", reason="test episode, not posted" if fresh else
                                  "episode older than a day")
        schedule(pack, cfg, now)
        media = [out_dir / n for n in pack["files"].values()]
        pack["hosted"] = hosting.publish_day(pack["day"], media)
        # Drive pack
        parent = drive.ensure_folder(cfg["drive"]["packs_folder_name"])
        day_folder = drive.ensure_folder(pack["day"], parent)
        for p in sorted(out_dir.iterdir()):
            if p.is_file() and not p.name.startswith("."):
                drive.upload(p, day_folder)
        pack["drive_folder"] = drive.folder_link(day_folder)
        save_state(pack)
        processed.append(pack["day"])
    return processed


def publish_due(cfg: dict, now: dt.datetime) -> None:
    from .publish import tiktok, youtube
    from .publish.meta import Meta
    meta = Meta(cfg["meta"]["graph_version"])
    for pack in load_states():
        due_posts = [p for p in pack["posts"] if p.get("due_utc")
                     and dt.datetime.fromisoformat(p["due_utc"]) <= now
                     and any(s["status"] in ("pending", "error") and s.get("attempts", 0) < 3
                             for s in p["platforms"].values())]
        if not due_posts:
            continue
        media_dir = OUT / pack["day"]
        if not media_dir.exists() or not any(media_dir.iterdir()):
            hosting.fetch_day(pack["day"], media_dir)
        for p in due_posts:
            if now - dt.datetime.fromisoformat(p["due_utc"]) > dt.timedelta(hours=48 if p.get("kind") == "reel" else 18):
                for st in p["platforms"].values():
                    if st["status"] in ("pending", "error"):
                        st.update(status="skipped", reason="too late")
                continue
            paths = [media_dir / a for a in p["assets"]]
            urls = [hosting.raw_url(pack["day"], a) for a in p["assets"]]
            cap = p["caption"]
            for plat, st in p["platforms"].items():
                if st["status"] not in ("pending", "error") or st.get("attempts", 0) >= 3:
                    continue
                st["attempts"] = st.get("attempts", 0) + 1
                try:
                    if not all(x.exists() for x in paths):
                        raise RuntimeError("media files missing")
                    rid = _publish_one(plat, p, paths, urls, cap, cfg, meta, youtube, tiktok)
                    if rid is None:
                        st.update(status="pending", reason="credentials not set yet")
                        st["attempts"] -= 1
                        continue
                    st.update(status="done", id=rid, at=now.isoformat())
                    try:
                        st["link"] = meta.permalink(plat, rid)
                    except Exception as e:  # the post is live; a missing link is cosmetic
                        log.warning("No link for %s on %s: %s", p["id"], plat, e)
                    log.info("Published %s to %s: %s", p["id"], plat, rid)
                except Exception as e:
                    st.update(status="error", error=str(e)[:500])
                    log.error("Publishing %s to %s failed: %s", p["id"], plat, e)
        save_state(pack)


def _publish_one(plat, p, paths, urls, cap, cfg, meta, youtube, tiktok):
    kind = p["kind"]
    if plat == "instagram":
        if not meta.ig_ready:
            return None
        if kind == "carousel":
            return meta.ig_carousel(urls, cap["instagram"])
        if kind in ("reel", "video"):
            return meta.ig_reel(paths[0], cap["instagram"])
        return meta.ig_image(urls[0], cap["instagram"])
    if plat == "facebook":
        if not meta.fb_ready:
            return None
        if kind in ("reel", "video"):
            return meta.fb_video(paths[0], cap["facebook"], title=cap.get("youtube_title", ""))
        return meta.fb_photos(paths, cap["facebook"])
    if plat == "youtube":
        if not youtube.ready():
            return None
        return youtube.upload_short(paths[0], cap["youtube_title"], cap["youtube_description"],
                                    [], cfg["platforms"]["youtube"].get("privacy", "private"))
    if plat == "tiktok":
        if not tiktok.ready():
            return None
        return tiktok.post_video(paths[0], cap["tiktok"], cfg["platforms"]["tiktok"].get("privacy", "SELF_ONLY"))
    raise ValueError(plat)


def test_post(cfg: dict, day: str, post_id: str, platforms: list[str]) -> None:
    """Publishes one post from a saved pack right now (manual test from the Actions tab)."""
    from .publish import tiktok, youtube
    from .publish.meta import Meta
    meta = Meta(cfg["meta"]["graph_version"])
    pack = json.loads(state_path(day).read_text())
    post = next(p for p in pack["posts"] if p["id"] == post_id)
    media_dir = OUT / day
    if not media_dir.exists():
        hosting.fetch_day(day, media_dir)
    paths = [media_dir / a for a in post["assets"]]
    urls = [hosting.raw_url(day, a) for a in post["assets"]]
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    for plat in platforms:
        st = post["platforms"].setdefault(plat, {})
        try:
            rid = _publish_one(plat, post, paths, urls, post["caption"], cfg, meta, youtube, tiktok)
            if rid is None:
                raise RuntimeError("credentials for this platform are not set")
            link = meta.permalink(plat, rid)
            st.update(status="done", id=rid, at=now, reason="manual test post", link=link)
            log.info("TEST POST %s to %s OK: id=%s link=%s", post_id, plat, rid, link)
        except Exception as e:
            st.update(status="error", error=str(e)[:500])
            log.error("TEST POST %s to %s FAILED: %s", post_id, plat, e)
    save_state(pack)


def write_status(cfg: dict) -> None:
    """STATUS.md at the repo root: the last 7 days at a glance."""
    lines = ["# Autopilot status", "", "Updated automatically after every run.", ""]
    for pack in reversed(load_states()[-7:]):
        lines += [f"## {pack['day']} · {pack['title']}", ""]
        if pack.get("drive_folder"):
            lines += [f"Pack: {pack['drive_folder']}", ""]
        lines += ["| Due (UTC) | Post | Instagram | Facebook | YouTube | TikTok |", "|---|---|---|---|---|---|"]
        for p in pack["posts"]:
            def cell(k):
                s = p["platforms"].get(k, {})
                txt = s.get("status", "-")
                if s.get("error"):
                    txt += f": {s['error'][:80]}"
                elif s.get("link"):
                    txt += f" ([view]({s['link']}))"
                elif s.get("reason") and txt in ("held", "skipped"):
                    txt += f" ({s['reason'][:60]})"
                return txt.replace("|", "/")
            lines.append(f"| {p.get('due_utc', '')[:16]} | {p['id']} | {cell('instagram')} | {cell('facebook')} | "
                         f"{cell('youtube')} | {cell('tiktok')} |")
        lines.append("")
    (ROOT / "STATUS.md").write_text("\n".join(lines), encoding="utf-8")


def run(now: dt.datetime | None = None) -> None:
    cfg = load_config()
    now = now or dt.datetime.now(dt.timezone.utc)
    process_new(cfg, now)
    publish_due(cfg, now)
    write_status(cfg)


def rebuild_headline(cfg: dict, day: str) -> None:
    """Makes the headline video for a saved day (with the story fallback) and swaps it into
    that day's headline slot if the slot has not been posted yet."""
    from .audio import from_drive, from_rss
    from .drive import Drive
    pack = json.loads(state_path(day).read_text())
    slot = next(x for x in cfg["schedule"] if x["kind"] == "headline")
    old = next(p for p in pack["posts"] if p["time"] == slot["time"])
    if any(st["status"] == "done" for st in old["platforms"].values()):
        log.info("Headline slot already posted; nothing to do")
        return
    sid = headline_story(pack["stories"], slot, cfg)
    st = pack["stories"][sid - 1]
    if not st.get("press"):
        log.warning("No story with a news headline today; keeping %s", old["id"])
        return
    d = dt.date.fromisoformat(day)
    drive, folder = Drive(), cfg["drive"]["scripts_folder_id"]
    f = next(x for x in drive.list_children(folder, f"name contains '{d.strftime('%d_%m_%Y')}'")
             if "transcript" in x["name"])
    t = parse(drive.download(f["id"]).decode("utf-8", errors="replace"), f["name"], cfg["show"]["host"])
    ep = episode_labels(t)
    media_dir = OUT / day
    if not media_dir.exists() or not any(media_dir.iterdir()):
        hosting.fetch_day(day, media_dir)
    work = media_dir / ".work"
    work.mkdir(parents=True, exist_ok=True)
    audio = from_drive(drive, folder, d, work) or from_rss(d, t.title, work, cfg.get("rss_feed_url"))
    with render.Renderer(media_dir) as r:
        bg = render.render_headline_vertical(r, st, sid, ep)
    mp4 = media_dir / f"story{sid}_headline_video.mp4"
    info = audiogram.headline_video(audio, bg, t.text, st.get("quote") or st["clip_text"], mp4)
    bg.unlink(missing_ok=True)
    shutil.rmtree(work, ignore_errors=True)
    files = sorted(x for x in media_dir.iterdir() if x.is_file() and not x.name.startswith("."))
    pack["hosted"] = hosting.publish_day(day, files)
    caps = captions.build({"stories": pack["stories"]}, ep, cfg)
    plats = {}
    for p in slot["platforms"]:
        pc = cfg["platforms"].get(p, {})
        plats[p] = {"status": "pending", "attempts": 0} if pc.get("enabled") else {"status": "disabled"}
    new = {"id": f"headline_{sid}", "kind": "video", "story": sid, "time": old["time"],
           "due_utc": old.get("due_utc"), "assets": [mp4.name], "caption": caps[f"headline_{sid}"],
           "platforms": plats, "review": {"hold": False, "reason": "headline video swapped in after the pack was built"}}
    pack["posts"][pack["posts"].index(old)] = new
    pack["clips"][f"headline_{sid}"] = {"file": mp4.name, **{k: float(v) if k != "aligned" else v for k, v in info.items()}}
    pack["files"][f"headline_video_{sid}"] = mp4.name
    save_state(pack)
    log.info("Headline slot now: %s (%s)", new["id"], info)


def rebuild_reels(cfg: dict, day: str) -> None:
    """Re-cuts the not-yet-posted reels of a saved day (e.g. after an alignment fix)."""
    from .audio import from_drive, from_rss
    from .drive import Drive
    pack = json.loads(state_path(day).read_text())
    todo = [p for p in pack["posts"] if p["kind"] == "reel"
            and not any(st["status"] == "done" for st in p["platforms"].values())]
    if not todo:
        log.info("No unposted reels")
        return
    d = dt.date.fromisoformat(day)
    drive, folder = Drive(), cfg["drive"]["scripts_folder_id"]
    f = next(x for x in drive.list_children(folder, f"name contains '{d.strftime('%d_%m_%Y')}'")
             if "transcript" in x["name"])
    t = parse(drive.download(f["id"]).decode("utf-8", errors="replace"), f["name"], cfg["show"]["host"])
    ep = episode_labels(t)
    media_dir = OUT / day
    if not media_dir.exists() or not any(media_dir.iterdir()):
        hosting.fetch_day(day, media_dir)
    work = media_dir / ".work"
    work.mkdir(parents=True, exist_ok=True)
    audio = from_drive(drive, folder, d, work) or from_rss(d, t.title, work, cfg.get("rss_feed_url"))
    if not audio:
        log.warning("No audio; keeping the reels as they are")
        return
    for p in todo:
        st = pack["stories"][p["story"] - 1]
        with render.Renderer(media_dir) as r:
            bg = r.png("audiogram_bg.html", f".story{st['id']}_audiogram_bg", 1080, 1920, s=st,
                       date_short=ep["date_short"], hl_size=render.headline_size(st["headline"], 92, 60, 48))
        mp4 = media_dir / p["assets"][0]
        info = audiogram.make(audio, bg, t.text, st["clip_text"], mp4)
        bg.unlink(missing_ok=True)
        old = pack["clips"].get(str(st["id"]), {})
        pack["clips"][str(st["id"])] = {"file": mp4.name, **{k: float(v) if k != "aligned" else v for k, v in info.items()}}
        log.info("Re-cut %s: was %s-%s, now %s", p["id"], old.get("start"), old.get("end"), info)
    shutil.rmtree(work, ignore_errors=True)
    files = sorted(x for x in media_dir.iterdir() if x.is_file() and not x.name.startswith("."))
    pack["hosted"] = hosting.publish_day(day, files)
    save_state(pack)
