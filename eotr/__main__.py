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
