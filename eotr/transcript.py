"""Parses a daily transcript file.

Expected shape (Markdown):
    # Episode title
    Date: Monday, November 30, 2026
    Spotify: https://open.spotify.com/episode/...
    Justin: paragraph...
    Justin: paragraph...
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

FILENAME_RE = re.compile(r"^(\d{2})_(\d{2})_(\d{4})_transcript_euroontherocks\.md$", re.I)


@dataclass
class Transcript:
    title: str
    date: dt.date
    spotify_url: str | None
    paragraphs: list[str]
    speaker: str = "Justin"
    raw: str = field(default="", repr=False)

    @property
    def text(self) -> str:
        return "\n\n".join(self.paragraphs)

    @property
    def word_count(self) -> int:
        return len(self.text.split())


def date_from_filename(name: str) -> dt.date | None:
    m = FILENAME_RE.match(name.strip())
    if not m:
        return None
    d, mth, y = (int(x) for x in m.groups())
    try:
        return dt.date(y, mth, d)
    except ValueError:
        return None


def _clean(line: str) -> str:
    line = line.replace("\\#", "#").replace("\\*", "*").replace("\\_", "_")
    return line.strip()


def parse(raw: str, filename: str | None = None, speaker: str = "Justin") -> Transcript:
    lines = [_clean(l) for l in raw.replace("\r\n", "\n").split("\n")]
    title, date, spotify = "", None, None
    paragraphs: list[str] = []
    speaker_re = re.compile(rf"^\**{re.escape(speaker)}\**\s*:\s*", re.I)
    generic_speaker_re = re.compile(r"^\**[A-Z][\w .'-]{0,30}\**\s*:\s+")
    for line in lines:
        if not line:
            continue
        if not title and line.startswith("#"):
            title = line.lstrip("#").strip()
            continue
        low = line.lower()
        if low.startswith("date:") and date is None:
            date = _parse_date(line.split(":", 1)[1])
            continue
        if low.startswith("spotify:") and spotify is None:
            m = re.search(r"https?://\S+", line)
            spotify = m.group(0).rstrip(").,") if m else None
            continue
        m = speaker_re.match(line)
        if m:
            paragraphs.append(line[m.end():].strip())
        elif generic_speaker_re.match(line) and not line.lower().startswith("http"):
            paragraphs.append(generic_speaker_re.sub("", line).strip())
        elif paragraphs:
            paragraphs[-1] += " " + line
        elif not title:
            title = line
    if filename and (fd := date_from_filename(filename)):
        date = date or fd
    if date is None:
        raise ValueError("Transcript has no date line and the file name has no date")
    return Transcript(title=title or "Euro on the Rocks", date=date, spotify_url=spotify,
                      paragraphs=[p for p in paragraphs if p], speaker=speaker, raw=raw)


def _parse_date(s: str) -> dt.date | None:
    s = s.strip().rstrip(".")
    for fmt in ("%A, %B %d, %Y", "%B %d, %Y", "%d %B %Y", "%A %d %B %Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def sentences(text: str) -> list[str]:
    """Splits text into sentences (good enough for spoken-word transcripts)."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\"“'])", text.strip())
    return [p.strip() for p in parts if p.strip()]


def normalise(s: str) -> str:
    s = s.lower()
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def find_span(haystack: str, needle: str) -> tuple[int, int] | None:
    """Finds needle in haystack by word sequence, ignoring case and punctuation.
    Returns (start_word_index, end_word_index_exclusive) in haystack words."""
    hw = normalise(haystack).split()
    nw = normalise(needle).split()
    if not nw:
        return None
    n = len(nw)
    for i in range(len(hw) - n + 1):
        if hw[i:i + n] == nw:
            return i, i + n
    # tolerant pass: allow up to 10% word mismatches
    best, best_i = 0, -1
    for i in range(len(hw) - n + 1):
        score = sum(1 for a, b in zip(hw[i:i + n], nw) if a == b)
        if score > best:
            best, best_i = score, i
    if best_i >= 0 and best >= 0.9 * n:
        return best_i, best_i + n
    return None
