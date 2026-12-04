"""Command line.

  python -m eotr run                      # what GitHub Actions runs every hour
  python -m eotr pack --transcript FILE   # build a pack locally (no posting)
        [--audio episode.mp3] [--plan plan.json] [--factcheck fc.json] [--out DIR]
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from . import pipeline
from .config import ROOT, load_config
from .transcript import parse


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="eotr")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    sub.add_parser("check")
    tp = sub.add_parser("test-post")
    tp.add_argument("--day", required=True)
    tp.add_argument("--post", required=True, help="e.g. quote_2, carousel, reel_1")
    tp.add_argument("--platforms", default="instagram,facebook")
    rr = sub.add_parser("rebuild-reels", help="re-cut a day's unposted reels")
    rr.add_argument("--day", required=True)
    rh = sub.add_parser("rebuild-headline", help="(re)make a day's headline video and put it in the headline slot")
    rh.add_argument("--day", required=True)
    hv = sub.add_parser("headline-video", help="make the headline video for a saved day into previews/")
    hv.add_argument("--day", required=True)
    hp = sub.add_parser("headline-preview", help="render headline cards for a saved day into previews/")
    hp.add_argument("--day", required=True)
    pk = sub.add_parser("pack")
    pk.add_argument("--transcript", required=True, type=Path)
    pk.add_argument("--audio", type=Path)
    pk.add_argument("--plan", type=Path, help="use this editorial plan instead of the LLM")
    pk.add_argument("--factcheck", type=Path, help="use this fact-check JSON instead of running it")
    pk.add_argument("--out", type=Path)
    a = ap.parse_args()

    if a.cmd == "run":
        pipeline.run()
        return
    if a.cmd == "check":
        from .publish.meta import Meta
        m = Meta(load_config()["meta"]["graph_version"])
        print("META_PAGE_TOKEN:", m.token_info() if m.token else "not set")
        if m.fb_ready:
            m.page_token()
        import requests, xml.etree.ElementTree as ET
        from .config import secret
        url = secret("RSS_FEED_URL") or load_config().get("rss_feed_url")
        if url:
            items = ET.fromstring(requests.get(url, timeout=60, headers={"User-Agent": "eotr-autopilot"}).content).findall("./channel/item")
            print(f"RSS: {len(items)} episodes")
            for it in items[:3]:
                enc = it.find("enclosure")
                print(" -", it.findtext("pubDate"), "|", it.findtext("title"), "|", enc.get("type") if enc is not None else "NO AUDIO",
                      enc.get("length") if enc is not None else "")
        return
    if a.cmd == "rebuild-reels":
        cfg = load_config()
        pipeline.rebuild_reels(cfg, a.day)
        pipeline.write_status(cfg)
        return
    if a.cmd == "rebuild-headline":
        cfg = load_config()
        pipeline.rebuild_headline(cfg, a.day)
        pipeline.write_status(cfg)
        return
    if a.cmd == "headline-video":
        import datetime as _dt
        import shutil
        from . import audiogram, render
        from .audio import from_drive, from_rss
        from .drive import Drive
        cfg = load_config()
        st = json.loads((ROOT / "state" / "episodes" / f"{a.day}.json").read_text())
        d = _dt.date.fromisoformat(a.day)
        drive, folder = Drive(), cfg["drive"]["scripts_folder_id"]
        f = next(x for x in drive.list_children(folder, f"name contains '{d.strftime('%d_%m_%Y')}'")
                 if "transcript" in x["name"])
        t = parse(drive.download(f["id"]).decode("utf-8", errors="replace"), f["name"], cfg["show"]["host"])
        out = ROOT / "previews" / a.day
        work = out / ".work"
        work.mkdir(parents=True, exist_ok=True)
        audio = from_drive(drive, folder, d, work) or from_rss(d, t.title, work, cfg.get("rss_feed_url"))
        ep = pipeline.episode_labels(t)
        n = len(st["stories"])
        for sid in sorted({pipeline._slot_story(x, n) for x in cfg["schedule"] if x["kind"] == "headline"}):
            s = st["stories"][sid - 1]
            if not s.get("press"):
                print("story", sid, "has no press headline")
                continue
            with render.Renderer(out) as r:
                bg = render.render_headline_vertical(r, s, sid, ep)
            info = audiogram.headline_video(audio, bg, t.text, s.get("quote") or s["clip_text"],
                                            out / f"story{sid}_headline_video.mp4")
            print("story", sid, info)
        shutil.rmtree(work, ignore_errors=True)
        return
    if a.cmd == "headline-preview":
        import re, time
        from . import factcheck, render
        st = json.loads((ROOT / "state" / "episodes" / f"{a.day}.json").read_text())
        out = ROOT / "previews" / a.day
        out.mkdir(parents=True, exist_ok=True)
        plan = {"stories": []}
        for s in st["stories"]:
            words = [w for w in re.findall(r"[A-Za-z]{5,}", s["dek"])][:4]
            reports = factcheck.search_news(" ".join([s.get("country") or s["kicker"].title()] + words), 10)
            reports += factcheck.search_news(s.get("country") or s["kicker"].title(), 10)
            time.sleep(2)
            s["press"] = factcheck.press_headline(s, {"web_sources": reports})
            print(s["kicker"], "->", s["press"])
            plan["stories"].append(s)
        import datetime as _dt
        d = _dt.date.fromisoformat(a.day)
        ep = {"date_short": d.strftime("%a %-d %b").upper()}
        with render.Renderer(out) as r:
            for i, s in enumerate(plan["stories"], 1):
                if s.get("press"):
                    render.render_headline(r, s, i, ep)
        return
    if a.cmd == "test-post":
        cfg = load_config()
        pipeline.test_post(cfg, a.day, a.post, a.platforms.split(","))
        pipeline.write_status(cfg)
        return
    cfg = load_config()
    t = parse(a.transcript.read_text(encoding="utf-8"), a.transcript.name, cfg["show"]["host"])
    out = a.out or ROOT / "out" / t.date.isoformat()
    plan = json.loads(a.plan.read_text()) if a.plan else None
    fc = json.loads(a.factcheck.read_text()) if a.factcheck else None
    pack = pipeline.build_pack(t, cfg, out, a.audio, plan_override=plan, fc_override=fc)
    print(f"Pack written to {out} ({len(pack['posts'])} posts, plan from {pack['plan_source']})")


if __name__ == "__main__":
    main()
