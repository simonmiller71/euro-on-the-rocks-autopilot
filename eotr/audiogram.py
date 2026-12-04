"""Cuts an audiogram clip from the episode audio and burns in a waveform and
word-by-word captions.

Locating the clip: the transcript has no timestamps, so the start is first
estimated from the word position (the voice is synthetic and steady), then
refined with faster-whisper word timestamps on a window around the estimate.
Without faster-whisper the estimate and evenly spaced captions are used.
"""
from __future__ import annotations

import difflib
import json
import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import ROOT
from .transcript import normalise

log = logging.getLogger(__name__)
FONT_DIR = ROOT / "assets" / "fonts"
W, H = 1080, 1920


@dataclass
class Word:
    text: str
    start: float
    end: float


def duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json",
                          str(path)], capture_output=True, text=True, check=True).stdout
    return float(json.loads(out)["format"]["duration"])


def _whisper_words(audio: Path, start: float, end: float) -> list[Word] | None:
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError:
        log.info("faster-whisper not installed; using estimated timings")
        return None
    try:
        import numpy as np
        # Decode with ffmpeg ourselves and hand Whisper a float32 array, so it never
        # touches PyAV (whose API changes broke file decoding inside faster-whisper).
        pcm = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.2f}", "-to", f"{end:.2f}",
                              "-i", str(audio), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                             check=True, capture_output=True).stdout
        samples = np.frombuffer(pcm, dtype=np.float32)
        model = WhisperModel("base.en", device="cpu", compute_type="int8")
        segs, _ = model.transcribe(samples, word_timestamps=True, language="en", vad_filter=False)
        words = [Word(w.word.strip(), start + w.start, start + w.end) for s in segs for w in (s.words or [])]
        return words or None
    except Exception as e:  # model download or decode problems: fall back
        log.warning("Whisper alignment failed: %s", e)
        return None


def locate(audio: Path, full_text: str, clip_text: str) -> tuple[float, float, list[Word], bool]:
    """Returns (start, end, words with absolute times, aligned_by_whisper) for clip_text."""
    total = duration(audio)
    all_words = normalise(full_text).split()
    clip_words_raw = clip_text.split()
    clip_norm = normalise(clip_text).split()
    # find clip position in transcript
    sm = difflib.SequenceMatcher(None, all_words, clip_norm, autojunk=False)
    m = sm.find_longest_match(0, len(all_words), 0, len(clip_norm))
    first_idx = max(0, m.a - m.b)
    rate = total / max(len(all_words), 1)
    est_start = first_idx * rate
    est_end = est_start + len(clip_norm) * rate
    for pad in (30, 120):  # music or an ad at the start can shift the clip by more than 30 s
        ww = _whisper_words(audio, max(0, est_start - pad), min(total, est_end + pad))
        if not ww:
            break
        heard = [normalise(w.text) for w in ww]
        sm2 = difflib.SequenceMatcher(None, heard, clip_norm, autojunk=False)
        mapping: dict[int, Word] = {}
        for blk in sm2.get_matching_blocks():
            if blk.size < 3:  # single-word hits in a wide window are often in the wrong place
                continue
            for k in range(blk.size):
                mapping[blk.b + k] = ww[blk.a + k]
        if len(mapping) >= 0.5 * len(clip_norm):
            words = _interpolate(clip_words_raw, clip_norm, mapping)
            span = words[-1].end - words[0].start
            expected = len(clip_norm) / 2.5  # Justin speaks about 2.5 words a second
            if 0.6 * expected <= span <= 1.5 * expected:
                return max(0, words[0].start - 0.15), min(total, words[-1].end + 0.35), words, True
            log.warning("Aligned span %.1fs is implausible for %d words; trying again", span, len(clip_norm))
            continue
        log.warning("Whisper match too weak (%d/%d words, window ±%ds)", len(mapping), len(clip_norm), pad)
    step = (est_end - est_start) / max(len(clip_words_raw), 1)
    words = [Word(t, est_start + i * step, est_start + (i + 1) * step) for i, t in enumerate(clip_words_raw)]
    return est_start, min(total, est_end + 0.3), words, False


def _interpolate(raw: list[str], norm: list[str], mapping: dict[int, Word]) -> list[Word]:
    # raw and norm word lists can differ in length when punctuation splits words;
    # map by proportional index
    n = len(norm)
    times: list[tuple[float, float] | None] = [None] * n
    for i, w in mapping.items():
        times[i] = (w.start, w.end)
    known = [i for i in range(n) if times[i]]
    for i in range(n):
        if times[i]:
            continue
        prev = max((k for k in known if k < i), default=None)
        nxt = min((k for k in known if k > i), default=None)
        if prev is not None and nxt is not None:
            a, b = times[prev][1], times[nxt][0]
            f = (i - prev) / (nxt - prev)
            s = a + (b - a) * f
            times[i] = (s, s + max(0.1, (b - a) / (nxt - prev)))
        elif prev is not None:
            s = times[prev][1] + 0.38 * (i - prev - 1)
            times[i] = (s, s + 0.38)
        else:
            e = times[nxt][0] - 0.38 * (nxt - i - 1)
            times[i] = (e - 0.38, e)
    out = []
    for j, text in enumerate(raw):
        k = min(n - 1, round(j * (n - 1) / max(len(raw) - 1, 1))) if n else 0
        out.append(Word(text, times[k][0], times[k][1]))
    return out


def _ass_time(t: float) -> str:
    t = max(t, 0)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _esc(s: str) -> str:
    return s.replace("\\", "").replace("{", "(").replace("}", ")")


def build_ass(words: list[Word], offset: float, clip_len: float, path: Path) -> None:
    groups: list[list[Word]] = []
    cur: list[Word] = []
    for w in words:
        cur.append(w)
        chars = sum(len(x.text) + 1 for x in cur)
        if chars >= 24 or w.text.endswith((".", "?", "!", ",")) and chars >= 12 or len(cur) >= 5:
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    lines = []
    for gi, g in enumerate(groups):
        g_end = groups[gi + 1][0].start if gi + 1 < len(groups) else g[-1].end + 0.6
        for wi, w in enumerate(g):
            start = w.start - offset
            end = (g[wi + 1].start if wi + 1 < len(g) else g_end) - offset
            if end <= 0 or start >= clip_len:
                continue
            text = " ".join(
                (r"{\c&H3DA3E8&}" + _esc(x.text) + r"{\c&HE6EFF4&}") if x is w else _esc(x.text) for x in g)
            lines.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(min(end, clip_len))},Cap,,0,0,0,,{text}")
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Inter ExtraBold,80,&H00E6EFF4,&H00E6EFF4,&H00261607,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,80,80,1060,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


def make(audio: Path, background_png: Path, full_text: str, clip_text: str, out: Path) -> dict:
    start, end, words, aligned = locate(audio, full_text, clip_text)
    clip_len = end - start
    ass = out.with_suffix(".ass")
    build_ass(words, start, clip_len, ass)
    fade_out = max(clip_len - 0.4, 0)
    filt = (
        f"[1:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS,"
        f"afade=t=in:d=0.25,afade=t=out:st={fade_out:.2f}:d=0.4,asplit=2[aout][awav];"
        f"[awav]volume=6,showwaves=s=920x200:scale=sqrt:mode=cline:rate=30:colors=0xE8A33D@1.0:draw=full,colorkey=0x000000:0.1:0.0[wave];"
        f"[0:v][wave]overlay=80:760:format=auto,"
        f"ass={ass.name}:fontsdir={FONT_DIR},format=yuv420p[v]"
    )
    cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", "30", "-i", str(background_png),
           "-i", str(audio), "-filter_complex", filt, "-map", "[v]", "-map", "[aout]",
           "-t", f"{clip_len:.3f}", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
           "-profile:v", "high", "-r", "30", "-c:a", "aac", "-b:a", "160k", "-ar", "44100",
           "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True, cwd=out.parent)
    ass.unlink(missing_ok=True)
    return {"start": round(start, 2), "end": round(end, 2), "seconds": round(clip_len, 1),
            "aligned": aligned}


def headline_video(audio: Path | None, picture: Path, full_text: str, voice_text: str, out: Path,
                   max_seconds: float = 20.0, silent_seconds: float = 10.0) -> dict:
    """Short vertical video of the headline card: a slow zoom on the picture with Justin's
    voice on that story underneath (or a quiet 10 s if the audio is missing)."""
    if audio:
        start, end, _, aligned = locate(audio, full_text, voice_text)
        end = min(end, start + max_seconds)
    else:
        start, end, aligned = 0.0, silent_seconds, False
    secs = end - start
    frames = int(round(secs * 30))
    fade_out = max(secs - 0.5, 0)
    vf = (f"[0:v]scale=2160:3840,zoompan=z='1+0.05*on/{max(frames, 1)}':"
          f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,"
          f"fade=t=in:d=0.4,fade=t=out:st={fade_out:.2f}:d=0.5,format=yuv420p[v]")
    if audio:  # Justin's voice as an amber waveform in the free space under the commentary line
        af = (f"[1:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS,"
              f"afade=t=in:d=0.25,afade=t=out:st={fade_out:.2f}:d=0.5,asplit=2[a][aw];"
              f"[aw]volume=9,showwaves=s=920x170:scale=sqrt:mode=cline:rate=30:colors=0xE8A33D@1.0:draw=full,"
              f"colorkey=0x000000:0.1:0.0[wave];[vz][wave]overlay=80:1250:format=auto,format=yuv420p[v]")
        vf = vf.replace(",format=yuv420p[v]", "[vz]")
        inputs = ["-i", str(audio)]
    else:
        af = "[1:a]anull[a]"
        inputs = ["-f", "lavfi", "-t", f"{secs:.2f}", "-i", "anullsrc=r=44100:cl=stereo"]
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(picture), *inputs,
           "-filter_complex", f"{vf};{af}", "-map", "[v]", "-map", "[a]", "-t", f"{secs:.3f}",
           "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-profile:v", "high", "-r", "30",
           "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    return {"start": round(start, 2), "end": round(end, 2), "seconds": round(secs, 1), "aligned": aligned}
