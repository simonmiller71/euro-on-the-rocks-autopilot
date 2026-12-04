import datetime as dt
import json
from pathlib import Path

from eotr import captions, editorial, pipeline
from eotr.config import load_config
from eotr.transcript import date_from_filename, parse

FX = Path(__file__).parent / "fixtures"
NAME = "30_11_2026_transcript_euroontherocks.md"


def transcript():
    return parse((FX / NAME).read_text(), NAME)


def test_parse():
    t = transcript()
    assert t.title == "Sad Night in Madrid"
    assert t.date == dt.date(2026, 11, 30)
    assert t.spotify_url.endswith("7zPtpPBeTnhbaaSkWw4VLT")
    assert len(t.paragraphs) == 16
    assert date_from_filename("01_12_2026_transcript_euroontherocks.md") == dt.date(2026, 12, 1)


def test_plan_and_captions():
    cfg = load_config()
    cfg["show"]["timezone"] = "Europe/Paris"
    t = transcript()
    sents, _ = editorial.numbered(t)
    plan = editorial._sanitise(json.loads((FX / "plan_2026-11-30.json").read_text()), sents, cfg)
    s1 = plan["stories"][0]
    assert s1["quote"].startswith("Brussels has a gift")
    lo, hi = cfg["content"]["clip_seconds"]
    secs = len(s1["clip_text"].split()) / editorial.WORDS_PER_SECOND
    assert lo - 1 <= secs <= hi + 1
    ep = pipeline.episode_labels(t)
    caps = captions.build(plan, ep, cfg)
    for key in ("carousel", "reel_1", "quote_2"):
        for text in caps[key].values():
            if "youtube_title" in text:
                continue
        assert "AI-generated" in caps[key]["instagram"]
    assert t.spotify_url in caps["reel_1"]["facebook"]


def test_heuristic_plan_without_llm():
    cfg = load_config()
    cfg["show"]["timezone"] = "Europe/Paris"
    t = transcript()
    sents, _ = editorial.numbered(t)
    plan = editorial._sanitise(editorial.heuristic_plan(t, sents, cfg), sents, cfg)
    countries = [s["country"] for s in plan["stories"]]
    assert countries[:3] == ["Spain", "Albania", "France"]


def test_schedule_moves_past_slots():
    cfg = load_config()
    cfg["show"]["timezone"] = "Europe/Paris"
    pack = {"posts": [{"time": "07:30"}, {"time": "12:30"}, {"time": "17:00"}]}
    now = dt.datetime(2026, 12, 1, 11, 0, tzinfo=dt.timezone.utc)  # 12:00 in Paris
    pipeline.schedule(pack, cfg, now)
    dues = [dt.datetime.fromisoformat(p["due_utc"]) for p in pack["posts"]]
    assert dues[0] == now + dt.timedelta(minutes=5)          # missed 07:30 -> asap
    assert dues[1] == now + dt.timedelta(minutes=65)               # keeps posts an hour apart
    assert dues[2] == dt.datetime(2026, 12, 1, 16, 0, tzinfo=dt.timezone.utc)  # 17:00 Paris kept
    assert dues == sorted(dues)


def test_schedule_catches_up_reels_first():
    cfg = load_config()
    cfg["show"]["timezone"] = "Europe/Paris"
    pack = {"posts": [{"time": "07:30", "kind": "carousel"}, {"time": "12:30", "kind": "reel"},
                      {"time": "17:00", "kind": "quote"}, {"time": "19:30", "kind": "reel"}]}
    now = dt.datetime(2026, 12, 1, 15, 0, tzinfo=dt.timezone.utc)  # 16:00 Paris
    pipeline.schedule(pack, cfg, now)
    order = sorted(pack["posts"], key=lambda p: p["due_utc"])
    assert [p["kind"] for p in order][:2] == ["reel", "carousel"]
    assert order[0]["due_utc"] == (now + dt.timedelta(minutes=5)).isoformat()


def test_headline_slot_prefers_video():
    cfg = load_config()
    t = transcript()
    sents, _ = editorial.numbered(t)
    plan = editorial._sanitise(json.loads((FX / "plan_2026-11-30.json").read_text()), sents, cfg)
    n = len(plan["stories"])
    for s in plan["stories"]:
        s["press"] = {"title": "A real headline about this story here", "outlet": "Reuters", "url": "u", "date": None}
    caps = captions.build(plan, pipeline.episode_labels(t), cfg)
    sid = min(next(s["story"] for s in cfg["schedule"] if s["kind"] == "headline"), n)
    files = {k: Path(f"{k}.png") for k in caps if not k.startswith("headline")}
    files.update({f"carousel_0{i}": Path(f"c{i}.png") for i in range(3)})
    files.update({f"card_{i}": Path(f"card{i}.png") for i in range(1, n + 1)})
    files[f"headline_{sid}"] = Path("h.png")
    files[f"headline_video_{sid}"] = Path(f"story{sid}_headline_video.mp4")
    posts = pipeline.plan_posts(plan, caps, files, cfg)
    hv = next(p for p in posts if p["id"] == f"headline_{sid}")
    assert hv["kind"] == "video" and hv["assets"] == [f"story{sid}_headline_video.mp4"]
    assert hv["platforms"]["instagram"]["status"] == "pending"
