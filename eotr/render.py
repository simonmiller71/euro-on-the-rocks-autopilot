"""Renders the branded cards to PNG with Chromium (Playwright)."""
from __future__ import annotations

import math
import os
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import ROOT

FONTS = (ROOT / "assets" / "fonts").as_uri()
env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape(["html"]))

LEFT = ["#E5483B", "#F08A5D", "#C2366B", "#F2B134"]
RIGHT = ["#2F7FE0", "#5BC236", "#7A5CFA", "#1FB5C9"]
CENTER = ["#E8A33D", "#B58BD8"]
OTHERS = "#9AA5B4"


def headline_size(text: str, base: int, min_size: int, chars_at_base: int) -> int:
    n = max(len(text), 1)
    return max(min_size, min(base, int(base * math.sqrt(chars_at_base / n))))


def seats_chart(sc: dict | None, width: int = 900) -> dict | None:
    if not sc:
        return None
    total = int(sc["total"])
    parties = [p for p in sc["parties"] if int(p.get("seats", 0)) > 0]
    named = sum(int(p["seats"]) for p in parties)
    if named > total:
        return None
    left = [p for p in parties if p.get("side") == "left"]
    right = [p for p in parties if p.get("side") == "right"]
    center = [p for p in parties if p.get("side") not in ("left", "right")]
    for group, pal in ((left, LEFT), (right, RIGHT), (center, CENTER)):
        for i, p in enumerate(group):
            p["c"] = p.get("color") or pal[i % len(pal)]
    ordered = left + center
    if total - named:
        ordered.append({"name": "Others", "seats": total - named, "c": OTHERS})
    ordered += right
    # hemicycle geometry
    rows = max(4, min(14, round(math.sqrt(total / 2.2))))
    r_out, r_in = width / 2 - 12, width / 2 * 0.36
    radii = [r_in + (r_out - r_in) * i / (rows - 1) for i in range(rows)]
    weights = sum(radii)
    per_row = [round(total * r / weights) for r in radii]
    per_row[-1] += total - sum(per_row)
    pts = []
    for r, k in zip(radii, per_row):
        for j in range(k):
            a = math.pi * (1 - (j / (k - 1) if k > 1 else 0.5))
            pts.append((a, r))
    pts.sort(key=lambda t: (-t[0], t[1]))
    cx, cy = width / 2, r_out + 12
    spacing = (r_out - r_in) / (rows - 1)
    dot_r = max(3.0, min(spacing * 0.42, (math.pi * r_out / max(per_row)) * 0.42))
    colors = [p["c"] for p in ordered for _ in range(int(p["seats"]))]
    dots = [{"x": round(cx + r * math.cos(a), 1), "y": round(cy - r * math.sin(a), 1), "c": c}
            for (a, r), c in zip(pts, colors)]
    legend = [p for p in parties if p in left] + [p for p in parties if p in center] + \
             [p for p in parties if p in right]
    if total - named:
        legend.append({"name": "Others", "seats": total - named, "c": OTHERS})
    return {"w": width, "h": int(cy + 14), "r": round(dot_r, 1), "dots": dots, "legend": legend,
            "total": total, "majority": sc.get("majority")}


class Renderer:
    def __init__(self, out_dir: Path):
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self._pw = self._browser = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        exe = os.environ.get("CHROMIUM_PATH")
        self._browser = self._pw.chromium.launch(executable_path=exe or None,
                                                 args=["--no-sandbox"] if exe else None)
        return self

    def __exit__(self, *a):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()

    def png(self, template: str, name: str, w: int, h: int, **ctx) -> Path:
        html = env.get_template(template).render(fonts=FONTS, w=w, h=h, pad=80 if h > w else 70, **ctx)
        tmp = self.out / f".{name}.html"
        tmp.write_text(html, encoding="utf-8")
        page = self._browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
        page.goto(tmp.as_uri())
        page.evaluate("document.fonts.ready")
        page.wait_for_timeout(150)
        path = self.out / f"{name}.png"
        page.screenshot(path=str(path), type="png")
        page.close()
        tmp.unlink(missing_ok=True)
        return path


def _date_label(iso: str | None) -> str:
    import datetime as _dt
    try:
        d = _dt.date.fromisoformat(iso or "")
    except ValueError:
        return ""
    return f"{d.day} {d.strftime('%b %Y')}"


def render_headline(r, s: dict, i: int, ep: dict) -> Path:
    press = s["press"]
    comment = s.get("tiktok_line") or s["headline"]
    return r.png("headline_square.html", f"story{i}_headline_square", 1080, 1080, s=s,
                 p={**press, "date_label": _date_label(press.get("date")) or ep["date_short"].title()},
                 date_short=ep["date_short"], comment=comment,
                 h_size=headline_size(press["title"], 62, 40, 70), c_size=headline_size(comment, 60, 44, 60))


def render_headline_vertical(r, s: dict, i: int, ep: dict) -> Path:
    """Tall version of the headline card, used as the picture of the headline video."""
    press = s["press"]
    comment = s.get("tiktok_line") or s["headline"]
    return r.png("headline_vertical.html", f".story{i}_headline_vertical", 1080, 1920, s=s,
                 p={**press, "date_label": _date_label(press.get("date")) or ep["date_short"].title()},
                 date_short=ep["date_short"], comment=comment,
                 h_size=headline_size(press["title"], 76, 48, 70), c_size=headline_size(comment, 76, 54, 60))


def render_all(plan: dict, ep: dict, out_dir: Path, host: str) -> dict[str, Path]:
    """Renders every image for the day. Returns {asset_key: path}."""
    files: dict[str, Path] = {}
    stories = plan["stories"]
    n_slides = len(stories) + 2
    with Renderer(out_dir) as r:
        files["carousel_00_cover"] = r.png(
            "cover_square.html", "carousel_00_cover", 1080, 1080,
            date_short=ep["date_short"], hook=plan.get("day_hook", ep["title"]), stories=stories,
            hl_size=headline_size(plan.get("day_hook", ""), 92, 60, 40))
        for i, s in enumerate(stories, start=1):
            chart_sq = seats_chart(s.get("seats_chart"), 620)
            files[f"carousel_{i:02d}"] = r.png(
                "story_square.html", f"carousel_{i:02d}_{s['kicker'].lower().replace(' ', '-')}",
                1080, 1080, s=s, slide=f"{i + 1}/{n_slides}", chart=chart_sq,
                hl_size=headline_size(s["headline"], 78 if chart_sq else 88, 52, 45))
            chart_v = seats_chart(s.get("seats_chart"), 900)
            files[f"card_{i}"] = r.png(
                "story_vertical.html", f"story{i}_card_vertical", 1080, 1920, s=s, chart=chart_v,
                date_short=ep["date_short"], hl_size=headline_size(s["headline"], 118, 72, 48))
            files[f"quote_{i}"] = r.png(
                "quote_square.html", f"story{i}_quote_square", 1080, 1080, s=s, host=host,
                date_long=ep["date_long"], q_size=headline_size(s["quote"], 68, 44, 90))
            if s.get("press"):
                files[f"headline_{i}"] = render_headline(r, s, i, ep)
                files[f"headline_bg_{i}"] = render_headline_vertical(r, s, i, ep)
            files[f"audiogram_bg_{i}"] = r.png(
                "audiogram_bg.html", f".story{i}_audiogram_bg", 1080, 1920, s=s,
                date_short=ep["date_short"], hl_size=headline_size(s["headline"], 92, 60, 48))
        files["carousel_99_cta"] = r.png(
            "cta_square.html", "carousel_99_cta", 1080, 1080, title=ep["title"], host=host,
            slide=f"{n_slides}/{n_slides}")
    return files
