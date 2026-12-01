import json
from pathlib import Path

from eotr import factcheck
from eotr.transcript import parse

FX = Path(__file__).parent / "fixtures"
NAME = "30_11_2026_transcript_euroontherocks.md"

RSS = b"""<?xml version="1.0"?><rss><channel>
<item><title>Sanchez resigns as Socialist leader after election defeat - CNN</title>
<link>https://news.google.com/a1</link><pubDate>Mon, 30 Nov 2026 14:00:00 GMT</pubDate>
<description>&lt;a href="x"&gt;Sanchez resigns&lt;/a&gt; as party leader</description><source url="https://www.cnn.com">CNN</source></item>
<item><title>PP wins 132 seats, Vox 52 - The Guardian</title>
<link>https://news.google.com/a2</link><pubDate>Mon, 30 Nov 2026 08:00:00 GMT</pubDate>
<description>results</description><source url="https://www.theguardian.com">The Guardian</source></item>
</channel></rss>"""


class FakeLLM:
    available = True

    def generate_json(self, prompt, system=None, temperature=0.6):
        if "search query" in prompt:
            return {"claims": [
                {"claim": "Sanchez expected to face pressure to step down", "quote": "expected to face pressure",
                 "story": "Spain", "query": "Sanchez step down"},
                {"claim": "PP won 132 seats", "quote": "one hundred thirty two seats", "story": "Spain", "query": "Spain election PP seats"}]}
        assert "[1] Sanchez resigns as Socialist leader" in prompt
        return {"claims": [
            {"n": 1, "verdict": "outdated", "correction": "Sanchez already resigned.", "outlets": ["CNN"], "evidence": [1]},
            {"n": 2, "verdict": "correct", "correction": "", "outlets": ["The Guardian"], "evidence": [2]}]}


def test_parse_news_rss():
    reps = factcheck.parse_news_rss(RSS)
    assert reps[0]["title"] == "Sanchez resigns as Socialist leader after election defeat"
    assert reps[0]["outlet"] == "CNN" and reps[0]["date"] == "2026-11-30"
    assert "<" not in reps[0]["snippet"]


def test_run_news_factcheck():
    t = parse((FX / NAME).read_text(), NAME)
    fc = factcheck.run(t, FakeLLM(), search=lambda q: factcheck.parse_news_rss(RSS))
    assert fc["status"] == "ok"
    probs = factcheck.problems(fc)
    assert len(probs) == 1 and probs[0]["verdict"] == "outdated"
    assert probs[0]["evidence"][0]["outlet"] == "CNN"
    assert "OUTDATED" in factcheck.to_markdown(fc)


class ListLLM(FakeLLM):
    def generate_json(self, prompt, system=None, temperature=0.6):
        out = super().generate_json(prompt, system, temperature)
        return out["claims"] if "search query" not in prompt else out  # judge answers with a bare list


def test_judge_answers_with_bare_list():
    t = parse((FX / NAME).read_text(), NAME)
    fc = factcheck.run(t, ListLLM(), search=lambda q: factcheck.parse_news_rss(RSS))
    assert fc["status"] == "ok" and len(factcheck.problems(fc)) == 1
