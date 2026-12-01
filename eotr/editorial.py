"""Turns a transcript (plus fact-check) into an editorial plan:
stories, headlines, quotes, audiogram clip ranges and caption text.

With a Gemini key the plan is written by the model; without one a simple
heuristic plan is built so the pipeline still produces a pack.
"""
from __future__ import annotations

import logging
import re

from . import factcheck as fcmod
from .llm import Gemini, LLMUnavailable
from .transcript import Transcript, sentences

log = logging.getLogger(__name__)
WORDS_PER_SECOND = 2.6  # steady AI voice; refined later from the real audio

SYSTEM = (
    "You are the social media editor of 'Euro on the Rocks', a daily AI-generated newscast about "
    "real European news, voiced by an AI host named Justin. The tone is dry, sharp and witty, never "
    "partisan name-calling, never clickbait that misstates facts. You write for Instagram, "
    "Facebook, TikTok and YouTube Shorts in English."
)

PROMPT = """Episode: "{title}" ({date}).

The transcript is split into numbered sentences:
{numbered}

Fact-check results (use corrections; never repeat a claim marked wrong or outdated):
{factcheck}

Build today's social plan. Choose the {max_stories} strongest distinct stories in the order of
social appeal (not episode order). Return ONLY JSON:
{{
  "day_hook": "the whole day in max 10 words, e.g. Spain voted. Albania burns. France strikes.",
  "stories": [
    {{
      "country": "Spain",
      "flag": "single flag emoji, or 🇪🇺 for EU-wide, 📈 for markets",
      "kicker": "THE COUNTRY NAME IN CAPS, e.g. SPAIN; or EU or MARKETS for non-country stories",
      "headline": "max 12 words in the show's dry voice, factually safe",
      "dek": "one factual sentence, max 25 words, using corrected facts",
      "stats": [{{"value": "132", "label": "seats for the PP"}}],
      "seats_chart": null or {{"total": 350, "majority": 176, "parties": [{{"name": "PP", "seats": 132, "side": "right"}}]}},
      "quote_sentences": [first, last],
      "clip_sentences": [first, last],
      "outlets": ["outlets that reported this story, from the fact-check"],
      "hashtags": ["#Spain", "#SpainElection"],
      "blurb": "2-3 sentence caption body for Instagram/Facebook, factual, with one wry line",
      "tiktok_line": "one punchy line, max 15 words",
      "youtube_title": "max 70 characters, no hashtags"
    }}
  ],
  "carousel_intro": "one line to open the carousel caption, max 15 words"
}}

Rules:
- quote_sentences: 1 to 2 consecutive sentence numbers holding the wittiest self-contained line
  of that story (8 to 35 words in total). It must not contain a wrong or outdated claim.
- clip_sentences: consecutive sentence numbers for a {clip_min}-{clip_max} second audio clip
  (about {words_min}-{words_max} words) that works on its own as a short sound bite: its first
  sentence is a strong hook that makes sense without context, and it ends on a punchline.
  Pick the clips of different stories, never two from the same story. It must not contain a wrong or outdated claim.
- stats: 0 to 3 hard numbers that are confirmed or corrected by the fact-check. Short labels.
- seats_chart only for election results with confirmed seat numbers; otherwise null. The parties
  you list are drawn; the rest is shown as "Others".
- Keep tenses exact: events scheduled for later (strikes, votes, meetings) stay in the future tense.
- Never invent facts, quotes or outlets that are not in the transcript or the fact-check.
"""

REVIEW_PROMPT = """These claims from today's episode were found to be WRONG or OUTDATED:
{problems}

Below are texts we are about to publish. For each id, answer whether it repeats or relies on one
of the wrong/outdated claims (as stated, not as corrected). Return ONLY JSON:
{{"items": [{{"id": "...", "repeats_wrong_claim": true|false, "which": "short reason or empty"}}]}}

Texts:
{items}
"""


def numbered(t: Transcript) -> tuple[list[str], str]:
    sents: list[str] = []
    for p in t.paragraphs:
        sents.extend(sentences(p))
    return sents, "\n".join(f"[{i}] {s}" for i, s in enumerate(sents))


def _fc_summary(fc: dict) -> str:
    if fc.get("status") != "ok":
        return "(fact-check unavailable: only use facts as stated, keep numbers minimal)"
    out = []
    for c in fc["claims"]:
        line = f"- [{c['verdict'].upper()}] {c['claim']}"
        if c["correction"]:
            line += f" -> {c['correction']}"
        if c["outlets"]:
            line += f" (outlets: {', '.join(c['outlets'])})"
        out.append(line)
    return "\n".join(out) or "(no claims returned)"


def build_plan(t: Transcript, fc: dict, llm: Gemini, cfg: dict) -> dict:
    sents, num = numbered(t)
    cmin, cmax = cfg["content"]["clip_seconds"]
    max_stories = cfg["content"]["max_stories"]
    plan = None
    if llm.available:
        prompt = PROMPT.format(
            title=t.title, date=t.date.isoformat(), numbered=num, factcheck=_fc_summary(fc),
            max_stories=max_stories, clip_min=cmin, clip_max=cmax,
            words_min=int(cmin * WORDS_PER_SECOND), words_max=int(cmax * WORDS_PER_SECOND))
        try:
            plan = llm.generate_json(prompt, system=SYSTEM)
            if isinstance(plan, list):
                plan = {"stories": plan}
            plan["source"] = "gemini"
            if not isinstance(plan.get("stories"), list):
                raise ValueError("plan has no stories list")
        except (LLMUnavailable, ValueError, AttributeError, TypeError) as e:
            log.warning("Editorial LLM failed, using heuristic plan: %s", e)
    if not plan or not plan.get("stories"):
        plan = heuristic_plan(t, sents, cfg)
    plan = _sanitise(plan, sents, cfg)
    plan["sentences"] = sents
    return plan


def _sanitise(plan: dict, sents: list[str], cfg: dict) -> dict:
    cmin, cmax = cfg["content"]["clip_seconds"]
    n = len(sents)
    stories = []
    for i, s in enumerate(plan.get("stories", [])[: cfg["content"]["max_stories"]], start=1):
        def rng(key, default):
            v = s.get(key) or default
            try:
                a, b = int(v[0]), int(v[-1])
            except (TypeError, ValueError, IndexError):
                a, b = default
            a, b = max(0, min(a, n - 1)), max(0, min(b, n - 1))
            return [min(a, b), max(a, b)]
        q = rng("quote_sentences", [0, 0])
        c = rng("clip_sentences", q)
        c = _fit_clip(sents, c, cmin, cmax)
        s["id"] = i
        s["quote_sentences"], s["clip_sentences"] = q, c
        s["quote"] = " ".join(sents[q[0]:q[1] + 1])
        s["clip_text"] = " ".join(sents[c[0]:c[1] + 1])
        s["kicker"] = (s.get("kicker") or s.get("country") or "EUROPE").upper()[:24]
        s["stats"] = [x for x in (s.get("stats") or []) if isinstance(x, dict) and x.get("value")][:3]
        s["outlets"] = [o for o in (s.get("outlets") or []) if o][:4]
        s["hashtags"] = [h if h.startswith("#") else "#" + h for h in (s.get("hashtags") or [])][:6]
        s.setdefault("flag", "🇪🇺")
        sc = s.get("seats_chart")
        if not (isinstance(sc, dict) and sc.get("total") and sc.get("parties")):
            s["seats_chart"] = None
        stories.append(s)
    plan["stories"] = stories
    return plan


def _fit_clip(sents: list[str], c: list[int], cmin: float, cmax: float) -> list[int]:
    """Grows or trims a sentence range so the estimated duration fits [cmin, cmax]."""
    def dur(a, b):
        return len(" ".join(sents[a:b + 1]).split()) / WORDS_PER_SECOND
    a, b = c
    while dur(a, b) > cmax and b > a:
        b -= 1
    while dur(a, b) < cmin and b + 1 < len(sents) and dur(a, b + 1) <= cmax:
        b += 1
    return [a, b]


# ---------------------------------------------------------------------------
# Heuristic fallback (no LLM): split by paragraph transitions.

COUNTRIES = ["Spain", "France", "Germany", "Italy", "Albania", "Poland", "Hungary", "Greece",
             "Portugal", "Netherlands", "Belgium", "Austria", "Sweden", "Finland", "Denmark",
             "Ireland", "Romania", "Bulgaria", "Serbia", "Ukraine", "Russia", "Czech", "Slovakia",
             "Croatia", "Slovenia", "Estonia", "Latvia", "Lithuania", "Britain", "United Kingdom",
             "Switzerland", "Norway", "Turkey", "Georgia", "Moldova", "Kosovo", "Bosnia"]
FLAGS = {"Spain": "🇪🇸", "France": "🇫🇷", "Germany": "🇩🇪", "Italy": "🇮🇹", "Albania": "🇦🇱",
         "Poland": "🇵🇱", "Hungary": "🇭🇺", "Greece": "🇬🇷", "Ukraine": "🇺🇦", "Britain": "🇬🇧",
         "Markets": "📈"}
CITY = {"Madrid": "Spain", "Paris": "France", "Tirana": "Albania", "Berlin": "Germany",
        "Rome": "Italy", "Warsaw": "Poland", "Budapest": "Hungary", "Athens": "Greece",
        "Kyiv": "Ukraine", "London": "Britain"}
TRANSITION = re.compile(r"^(meanwhile|now\b|and\s+\w+,|let us start|turning to|over in|in other news)", re.I)


def _country(text: str) -> str:
    head = text[:300]
    if re.search(r"\b(markets?|euro is|ECB|central bank)\b", head) and "stormed" not in head:
        return "Markets"
    for city, c in CITY.items():
        if city in head:
            return c
    counts = {c: text.count(c) for c in COUNTRIES}
    best = max(counts, key=counts.get)
    return best if counts[best] else "Europe"


def heuristic_plan(t: Transcript, sents: list[str], cfg: dict) -> dict:
    paras = t.paragraphs
    body = paras[1:-1] if len(paras) > 3 else paras
    groups: list[list[str]] = []
    for p in body:
        if not groups or TRANSITION.match(p):
            groups.append([p])
        else:
            groups[-1].append(p)
    merged: list[list[str]] = []
    for g in groups:  # a transition inside the same story ("Now, the interesting part...")
        if merged and _country(" ".join(g)) == _country(" ".join(merged[-1])):
            merged[-1].extend(g)
        else:
            merged.append(g)
    groups = [g for g in merged if len(" ".join(g).split()) > 60]
    stories = []
    idx = {s: i for i, s in enumerate(sents)}
    for g in groups[: cfg["content"]["max_stories"]]:
        text = " ".join(g)
        ss = [s for p in g for s in sentences(p)]
        ids = [idx[s] for s in ss if s in idx]
        if not ids:
            continue
        country = _country(text)
        cands = [s for s in ss if 8 <= len(s.split()) <= 30]
        quote = max(cands[len(cands) // 2:] or cands or ss[:1], key=lambda s: len(s))
        qi = idx.get(quote, ids[0])
        stories.append({
            "country": country, "flag": FLAGS.get(country, "🇪🇺"), "kicker": country,
            "headline": _cap(_shorten(re.sub(r"^(meanwhile|now|and)\s*,?\s*(in\s+\w+,\s*)?", "", ss[0], flags=re.I), 12)),
            "dek": _shorten(ss[1] if len(ss) > 1 else ss[0], 25),
            "stats": [],
            "seats_chart": None, "quote_sentences": [qi, qi], "clip_sentences": [ids[0], ids[0]],
            "outlets": [], "hashtags": [f"#{country.replace(' ', '')}"],
            "blurb": " ".join(ss[:2]), "tiktok_line": _shorten(ss[0], 15),
            "youtube_title": _shorten(ss[0], 10)[:70],
        })
    return {"day_hook": _shorten(t.title, 10), "stories": stories,
            "carousel_intro": f"{t.title}: today in Europe.", "source": "heuristic"}


def _shorten(s: str, words: int) -> str:
    w = s.split()
    return s if len(w) <= words else " ".join(w[:words]).rstrip(",;:") + "…"


# ---------------------------------------------------------------------------

def review(items: dict[str, str], fc: dict, llm: Gemini) -> dict[str, dict]:
    """Checks outgoing texts against wrong/outdated claims.
    Returns {id: {"hold": bool, "reason": str}}."""
    probs = fcmod.problems(fc)
    if fc.get("status") != "ok":
        return {k: {"hold": None, "reason": "fact-check unavailable"} for k in items}
    if not probs:
        return {k: {"hold": False, "reason": ""} for k in items}
    plist = "\n".join(f"- {p['claim']} (correct: {p['correction']}) [said as: {p['quote']}]" for p in probs)
    ilist = "\n".join(f"[{k}] {v}" for k, v in items.items())
    try:
        res = llm.generate_json(REVIEW_PROMPT.format(problems=plist, items=ilist), temperature=0)
        out = {k: {"hold": False, "reason": ""} for k in items}
        for it in (res.get("items", []) if isinstance(res, dict) else res):
            if not isinstance(it, dict):
                continue
            if it.get("id") in out and it.get("repeats_wrong_claim"):
                out[it["id"]] = {"hold": True, "reason": it.get("which", "")}
        return out
    except (LLMUnavailable, ValueError, AttributeError, TypeError) as e:
        log.warning("Review step failed: %s", e)
        return {k: {"hold": None, "reason": "review unavailable"} for k in items}


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]
