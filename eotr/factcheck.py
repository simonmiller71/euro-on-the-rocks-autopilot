"""Fact-checks the episode against recent news reports, for free: Gemini pulls out the
claims and a search query for each, Google News RSS supplies matching reports, and Gemini
judges each claim against those reports only.

The result feeds the editorial step (so posts use corrected facts) and the
review gate (so a post that repeats a wrong claim is held, not published).
"""
from __future__ import annotations

import datetime as dt
import email.utils
import html
import logging
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

import requests

from .llm import Gemini, LLMUnavailable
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
    "You are a meticulous news fact-checker for a daily European news podcast. Be strict about "
    "numbers, names, offices, dates and whether events already happened."
)

EXTRACT = """Episode date: {date}
Episode title: {title}

Transcript:
<<<
{text}
>>>

Pick the {n} most important checkable factual claims (numbers, names, offices, dates, results,
events said to have happened or to be scheduled). Skip opinions and jokes. For each, write a short
news search query (3 to 7 words, names and key nouns, no quotes) that would find reporting on it.

Return ONLY JSON: {{"claims": [{{"claim": "...", "quote": "exact words from the transcript, max 25 words",
"story": "one or two words, e.g. Spain election", "query": "..."}}]}}
"""

JUDGE = """Episode date: {date}. Today is {today}.

Claims made in the episode:
{claims}

News reports found for them (headline, outlet, date, snippet):
{evidence}

For each claim, judge it ONLY against these reports:
- "correct": a report confirms it.
- "wrong": a report clearly contradicts it (different number, name, result).
- "outdated": it was true or expected, but reports show events moved on (e.g. someone already resigned).
- "unverified": the reports do not settle it. Use this whenever in doubt.

Return ONLY JSON: {{"claims": [{{"n": 1, "verdict": "...", "correction": "accurate version or empty",
"outlets": ["outlets of the reports you relied on"], "evidence": [report numbers]}}]}}
"""

NEWS_RSS = "https://news.google.com/rss/search"


def search_news(query: str, limit: int = 6) -> list[dict]:
    """Free news search via Google News RSS (no key). Returns recent reports."""
    try:
        r = requests.get(NEWS_RSS, timeout=30, headers={"User-Agent": "Mozilla/5.0 eotr-autopilot"},
                         params={"q": f"{query} when:7d", "hl": "en-GB", "gl": "GB", "ceid": "GB:en"})
        r.raise_for_status()
        return parse_news_rss(r.content, limit)
    except (requests.RequestException, ET.ParseError) as e:
        log.warning("News search failed for %r: %s", query, e)
        return []


def parse_news_rss(xml: bytes, limit: int = 6) -> list[dict]:
    out = []
    for it in ET.fromstring(xml).findall("./channel/item")[:limit]:
        title = (it.findtext("title") or "").strip()
        src_el = it.find("source")
        outlet = (src_el.text or "").strip() if src_el is not None else ""
        if outlet and title.endswith(" - " + outlet):
            title = title[: -len(outlet) - 3]
        desc = re.sub(r"<[^>]+>", " ", html.unescape(it.findtext("description") or ""))
        desc = re.sub(r"\s+", " ", desc).strip()
        try:
            date = email.utils.parsedate_to_datetime(it.findtext("pubDate") or "").date().isoformat()
        except (TypeError, ValueError):
            date = ""
        out.append({"title": title, "outlet": outlet or outlet_name(it.findtext("link") or ""),
                    "date": date, "url": (it.findtext("link") or "").strip(), "snippet": desc[:300]})
    return out


def outlet_name(url_or_title: str) -> str:
    s = url_or_title.strip()
    host = urlparse(s).netloc if "://" in s else s
    host = host.lower().removeprefix("www.")
    for dom, name in OUTLETS.items():
        if host == dom or host.endswith("." + dom):
            return name
    return host or s


def run(t: Transcript, llm: Gemini, n_claims: int = 12, search=search_news) -> dict:
    try:
        return _run(t, llm, n_claims, search)
    except Exception as e:  # never let the fact-check crash the day's pack
        log.exception("Fact-check crashed")
        return {"status": "unavailable", "reason": f"fact-check error: {e}"[:300], "claims": []}


def _run(t: Transcript, llm: Gemini, n_claims: int, search) -> dict:
    if not llm.available:
        return {"status": "unavailable", "reason": "GEMINI_API_KEY not set", "claims": []}
    try:
        ext = llm.generate_json(EXTRACT.format(date=t.date.isoformat(), title=t.title, text=t.text, n=n_claims),
                                system=SYSTEM, temperature=0.2)
        claims = [c for c in (ext.get("claims", []) if isinstance(ext, dict) else ext)
                  if isinstance(c, dict) and c.get("claim")][:n_claims]
        reports, seen = [], set()
        for c in claims:
            time.sleep(2)  # be polite to the free news feed
            c["refs"] = []
            for rep in search(str(c.get("query") or c["claim"])[:120]):
                if rep["url"] in seen:
                    c["refs"].append(next(i for i, x in enumerate(reports, 1) if x["url"] == rep["url"]))
                    continue
                seen.add(rep["url"])
                reports.append(rep)
                c["refs"].append(len(reports))
        if not reports:
            return {"status": "unavailable", "reason": "news search returned nothing", "claims": []}
        claims_txt = "\n".join(f"{i}. {c['claim']} (said as: {c.get('quote', '')}) [reports {c['refs']}]"
                               for i, c in enumerate(claims, 1))
        ev_txt = "\n".join(f"[{i}] {r['title']} | {r['outlet']} | {r['date']} | {r['snippet'][:200]}"
                           for i, r in enumerate(reports, 1))
        judged = llm.generate_json(JUDGE.format(date=t.date.isoformat(), today=dt.date.today().isoformat(),
                                                claims=claims_txt, evidence=ev_txt), system=SYSTEM, temperature=0)
    except (LLMUnavailable, ValueError) as e:
        log.warning("Fact-check failed: %s", e)
        return {"status": "unavailable", "reason": str(e)[:300], "claims": []}
    if isinstance(judged, dict):
        judged = judged.get("claims", [])
    verdicts = {}
    for k, j in enumerate(judged or [], 1):
        if isinstance(j, dict):
            try:
                verdicts[int(j.get("n", k))] = j
            except (TypeError, ValueError):
                verdicts[k] = j
    clean = []
    for i, c in enumerate(claims, 1):
        j = verdicts.get(i, {})
        verdict = str(j.get("verdict", "unverified")).lower().strip()
        if verdict not in {"correct", "wrong", "outdated", "unverified"}:
            verdict = "unverified"
        used = [reports[k - 1] for k in (j.get("evidence") or []) if isinstance(k, int) and 0 < k <= len(reports)]
        clean.append({
            "claim": str(c.get("claim", ""))[:300], "quote": str(c.get("quote", ""))[:300],
            "verdict": verdict, "correction": str(j.get("correction", "") or "")[:400],
            "story": str(c.get("story", ""))[:60],
            "outlets": list(dict.fromkeys([str(o) for o in (j.get("outlets") or [])] + [u["outlet"] for u in used]))[:5],
            "evidence": [{"title": u["title"], "outlet": u["outlet"], "url": u["url"], "date": u["date"]} for u in used][:4],
        })
    web = [{"title": r["title"], "url": r["url"], "outlet": r["outlet"], "date": r.get("date", "")} for r in reports]
    log.info("Fact-check: %d claims, %d news reports, %d problems", len(clean), len(reports),
             sum(c["verdict"] in ("wrong", "outdated") for c in clean))
    return {"status": "ok", "method": "news-search", "claims": clean, "web_sources": web}


MAJOR = {"Reuters", "AP", "BBC", "The Guardian", "Financial Times", "Politico Europe", "Euronews",
         "DW", "France 24", "Le Monde", "The New York Times", "Bloomberg", "AFP", "The Economist",
         "El País", "Der Spiegel", "The Independent", "Sky News", "The Times", "The Telegraph"}


def press_headline(story: dict, fc: dict) -> dict | None:
    """Picks a real outlet's headline about this story, from the reports the fact-check
    read, for the headline card. Prefers reports that backed a correct claim."""
    country = (story.get("country") or "").lower()
    words = {w for w in re.findall(r"[a-z]{5,}", (story.get("headline", "") + " " + story.get("dek", "")).lower())}
    wanted = {o.lower() for o in story.get("outlets", [])}
    cands: dict[str, tuple[float, dict]] = {}

    def consider(r: dict, bonus: float) -> None:
        title = (r.get("title") or "").strip()
        if not title or not r.get("outlet") or not 25 <= len(title) <= 140:
            return
        low = title.lower()
        overlap = len((words - {country}) & set(re.findall(r"[a-z]{5,}", low)))
        if overlap < 2:  # must be about this story, not just the same country
            return
        score = bonus + overlap * 0.6
        if country and country in low:
            score += 2
        if r["outlet"].lower() in wanted:
            score += 1
        if r["outlet"] in MAJOR:
            score += 1
        if score > cands.get(r["url"], (-1, None))[0]:
            cands[r["url"]] = (score, r)

    for c in fc.get("claims", []):
        if c.get("verdict") in ("wrong", "outdated"):
            continue
        same_story = country and country in (c.get("story", "") + " " + c.get("claim", "")).lower()
        for r in c.get("evidence", []):
            consider(r, (2 if same_story else 0) + (1 if c.get("verdict") == "correct" else 0))
    for r in fc.get("web_sources", []):
        consider(r, 0)
    if not cands:
        return None
    score, best = max(cands.values(), key=lambda x: x[0])
    if score < 3:
        return None
    return {"title": best["title"], "outlet": best["outlet"], "url": best["url"], "date": best.get("date", "")}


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
