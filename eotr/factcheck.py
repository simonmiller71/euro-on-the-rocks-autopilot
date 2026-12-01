"""Fact-checks the episode against live web results (Gemini + Google Search).

The result feeds the editorial step (so posts use corrected facts) and the
review gate (so a post that repeats a wrong claim is held, not published).
"""
from __future__ import annotations

import logging
from urllib.parse import urlparse

from .llm import Gemini, LLMUnavailable, parse_json
from .transcript import Transcript

log = logging.getLogger(__name__)

OUTLETS = {
    "theguardian.com": "The Guardian", "bbc.com": "BBC", "bbc.co.uk": "BBC", "cnn.com": "CNN",
    "dw.com": "DW", "reuters.com": "Reuters", "apnews.com": "AP", "politico.eu": "Politico Europe",
    "euronews.com": "Euronews", "france24.com": "France 24", "lemonde.fr": "Le Monde",
    "aljazeera.com": "Al Jazeera", "ft.com": "Financial Times", "bloomberg.com": "Bloomberg",
    "telegraph.co.uk": "The Telegraph", "time.com": "TIME", "elpais.com": "El País",
    "spiegel.de": "Der Spiegel", "lefigaro.fr": "Le Figaro", "nytimes.com": "The New York Times",
    "economist.com": "The Economist", "wsj.com": "WSJ", "cnbc.com": "CNBC", "ecb.europa.eu": "ECB",
    "ec.europa.eu": "European Commission", "europa.eu": "EU", "ansa.it": "ANSA", "afp.com": "AFP",
    "independent.co.uk": "The Independent", "rfi.fr": "RFI", "balkaninsight.com": "Balkan Insight",
}

SYSTEM = (
    "You are a meticulous news fact-checker for a daily European news podcast. "
    "Use Google Search to verify claims against reporting published on or shortly before the "
    "episode date. Be strict about numbers, names, titles and whether events already happened."
)

PROMPT = """Episode date: {date}
Episode title: {title}

Transcript:
<<<
{text}
>>>

Pick the {n} most important checkable factual claims (numbers, names, offices, dates, results,
events said to have happened or to be scheduled). Skip opinions and jokes.
Verify each one with Google Search as of {date}.

Answer with ONLY a JSON array, no prose, where each item is:
{{"claim": "the claim as said in the episode (short)",
  "quote": "the exact words from the transcript that make the claim (max 25 words)",
  "verdict": "correct" | "wrong" | "outdated" | "unverified",
  "correction": "the accurate version, or empty if correct",
  "story": "one or two words naming the story, e.g. Spain election",
  "outlets": ["names of the news outlets you used, e.g. Reuters"]}}
"""


def outlet_name(url_or_title: str) -> str:
    s = url_or_title.strip()
    host = urlparse(s).netloc if "://" in s else s
    host = host.lower().removeprefix("www.")
    for dom, name in OUTLETS.items():
        if host == dom or host.endswith("." + dom):
            return name
    return host or s


def run(t: Transcript, llm: Gemini, n_claims: int = 12) -> dict:
    if not llm.available:
        return {"status": "unavailable", "reason": "GEMINI_API_KEY not set", "claims": []}
    prompt = PROMPT.format(date=t.date.isoformat(), title=t.title, text=t.text, n=n_claims)
    try:
        text, sources = llm.grounded(prompt, system=SYSTEM)
        claims = parse_json(text)
        if isinstance(claims, dict):
            claims = claims.get("claims", [])
    except (LLMUnavailable, ValueError) as e:
        log.warning("Fact-check failed: %s", e)
        return {"status": "unavailable", "reason": str(e)[:300], "claims": []}
    clean = []
    for c in claims or []:
        if not isinstance(c, dict) or not c.get("claim"):
            continue
        verdict = str(c.get("verdict", "unverified")).lower().strip()
        if verdict not in {"correct", "wrong", "outdated", "unverified"}:
            verdict = "unverified"
        clean.append({
            "claim": str(c.get("claim", ""))[:300],
            "quote": str(c.get("quote", ""))[:300],
            "verdict": verdict,
            "correction": str(c.get("correction", "") or "")[:400],
            "story": str(c.get("story", ""))[:60],
            "outlets": [str(o) for o in (c.get("outlets") or [])][:5],
        })
    web = [{"title": s["title"], "url": s["url"], "outlet": outlet_name(s["title"] or s["url"])}
           for s in sources]
    return {"status": "ok", "claims": clean, "web_sources": web}


def problems(fc: dict) -> list[dict]:
    return [c for c in fc.get("claims", []) if c["verdict"] in ("wrong", "outdated")]


def to_markdown(fc: dict) -> str:
    if fc.get("status") != "ok":
        return f"# Fact-check\n\nThe fact-check did not run: {fc.get('reason', 'unknown reason')}.\n"
    icon = {"correct": "OK", "wrong": "WRONG", "outdated": "OUTDATED", "unverified": "UNVERIFIED"}
    lines = ["# Fact-check", ""]
    probs = problems(fc)
    lines.append(f"{len(fc['claims'])} claims checked, {len(probs)} need a correction.\n")
    for c in fc["claims"]:
        lines.append(f"- **{icon[c['verdict']]}**: {c['claim']}")
        if c["correction"]:
            lines.append(f"  - Correction: {c['correction']}")
        if c["outlets"]:
            lines.append(f"  - Checked against: {', '.join(c['outlets'])}")
    if fc.get("web_sources"):
        lines += ["", "## Search results used", ""]
        seen = set()
        for s in fc["web_sources"]:
            if s["url"] in seen:
                continue
            seen.add(s["url"])
            lines.append(f"- [{s['outlet']}]({s['url']})")
    return "\n".join(lines) + "\n"
