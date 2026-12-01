"""Finds the episode audio: an MP3/M4A next to the transcript in Drive, or the
show's RSS feed (Spotify for Creators: Settings > Availability > RSS feed)."""
from __future__ import annotations

import datetime as dt
import email.utils
import logging
import xml.etree.ElementTree as ET
from difflib import SequenceMatcher
from pathlib import Path

import requests

from .config import secret

log = logging.getLogger(__name__)


def from_drive(drive, folder_id: str, date: dt.date, dest_dir: Path) -> Path | None:
    prefix = date.strftime("%d_%m_%Y")
    for f in drive.list_children(folder_id, f"name contains '{prefix}'"):
        if f["mimeType"].startswith("audio/") or f["name"].lower().endswith((".mp3", ".m4a", ".wav")):
            dest = dest_dir / ("episode" + Path(f["name"]).suffix.lower())
            drive.download(f["id"], dest)
            log.info("Audio from Drive: %s", f["name"])
            return dest
    return None


def from_rss(date: dt.date, title: str, dest_dir: Path, feed_url: str | None = None) -> Path | None:
    feed_url = secret("RSS_FEED_URL") or feed_url
    if not feed_url:
        return None
    try:
        xml = requests.get(feed_url, timeout=60, headers={"User-Agent": "eotr-autopilot"}).content
        items = ET.fromstring(xml).findall("./channel/item")
    except (requests.RequestException, ET.ParseError) as e:
        log.warning("RSS feed unreadable: %s", e)
        return None
    best, best_score = None, 0.0
    for it in items[:30]:
        enc = it.find("enclosure")
        if enc is None or not enc.get("url"):
            continue
        it_title = (it.findtext("title") or "").strip()
        score = SequenceMatcher(None, it_title.lower(), title.lower()).ratio()
        try:
            pub = email.utils.parsedate_to_datetime(it.findtext("pubDate") or "").date()
            if abs((pub - date).days) <= 1:
                score += 0.6
        except (TypeError, ValueError):
            pass
        if score > best_score:
            best, best_score = enc.get("url"), score
    if not best or best_score < 0.6:
        log.info("No RSS item matched %s (%s)", date, title)
        return None
    dest = dest_dir / "episode.mp3"
    with requests.get(best, stream=True, timeout=300, headers={"User-Agent": "eotr-autopilot"}) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    log.info("Audio from RSS (match %.2f)", best_score)
    return dest
