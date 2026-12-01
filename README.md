# Euro on the Rocks autopilot

Every day, hands-off, for free:

1. Picks up the new transcript from the Google Drive "scripts" folder.
2. Fact-checks the episode against live news (Gemini with Google Search, free tier).
3. Picks the day's strongest stories and writes headlines, quotes and captions in the
   show's voice, using the corrected facts.
4. Renders branded cards, a carousel, quote cards and audiogram reels (the episode's own
   audio with a waveform and word-by-word captions).
5. Saves a ready-to-post pack to Drive (`Euro on the Rocks - social packs/<date>/`).
6. Posts to Instagram and Facebook at set times. Uploads Shorts to YouTube (private until
   Google's audit) and, once approved, TikTok.

Any post that repeats a claim the fact-check found wrong is **held**: it stays in the Drive
pack but is not published. `STATUS.md` shows what went out, what was held and why.

- Setup (once, ~45 min): [docs/SETUP.md](docs/SETUP.md)
- Posting times, platforms, hashtags: [config.yaml](config.yaml)
- Runs on GitHub Actions every hour: [.github/workflows/autopilot.yml](.github/workflows/autopilot.yml)

## Local run

```bash
pip install -r requirements.txt && python -m playwright install chromium
python -m eotr pack --transcript tests/fixtures/30_11_2026_transcript_euroontherocks.md \
  --plan tests/fixtures/plan_2026-11-30.json --factcheck tests/fixtures/factcheck_2026-11-30.json
python -m pytest -q tests
```
