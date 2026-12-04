"""Assembles platform captions. The model writes the body; this module always
adds the episode link, the AI disclosure, sources and hashtags, so those can
never be forgotten."""
from __future__ import annotations


def _tags(cfg: dict, story_tags: list[str], limit: int) -> str:
    seen, out = set(), []
    for t in story_tags + cfg["content"]["hashtags_base"]:
        k = t.lower()
        if k not in seen:
            seen.add(k)
            out.append(t)
    return " ".join(out[:limit])


def _sources(outlets: list[str]) -> str:
    return f" Sources: {', '.join(outlets)}." if outlets else ""


def build(plan: dict, ep: dict, cfg: dict) -> dict:
    """ep: {title, date_label, spotify_url}. Returns captions keyed by post id."""
    disclosure = cfg["show"]["ai_disclosure"]
    link = ep.get("spotify_url") or cfg["show"]["spotify_show_url"]
    stories = plan["stories"]
    all_outlets = sorted({o for s in stories for o in s["outlets"]})
    all_tags = [t for s in stories for t in s["hashtags"][:2]]
    caps: dict[str, dict] = {}

    lines = "\n".join(f"{i}. {s['flag']} {s['headline']}" for i, s in enumerate(stories, 1))
    caps["carousel"] = {
        "instagram": f"{plan.get('carousel_intro') or plan.get('day_hook')} ⬅️ Swipe for today in Europe.\n\n"
                     f"{lines}\n\n🎧 Full episode on Spotify, link in bio.\n\n{disclosure}"
                     f"{_sources(all_outlets)}\n\n{_tags(cfg, all_tags, 10)}",
        "facebook": f"{ep['title']}: {plan.get('day_hook', '')}\n\n"
                    + "\n".join(f"{s['flag']} {s['dek']}" for s in stories)
                    + f"\n\n🎧 Listen: {link}\n\n{disclosure}{_sources(all_outlets)}",
    }
    for s in stories:
        sid = s["id"]
        src = _sources(s["outlets"])
        tags = _tags(cfg, s["hashtags"], 8)
        caps[f"reel_{sid}"] = {
            "instagram": f"{s['flag']} {s['headline']}\n\n{s['blurb']}\n\n🎧 Full episode on Spotify, link in bio.\n\n"
                         f"{disclosure}{src}\n\n{tags}",
            "facebook": f"{s['flag']} {s['headline']}\n\n{s['blurb']}\n\n🎧 Full episode: {link}\n\n{disclosure}{src}",
            "tiktok": f"{s['tiktok_line']} Full episode: link in bio. {disclosure}{src} "
                      f"{_tags(cfg, s['hashtags'], 5)}"[:2150],
            "youtube_title": (s.get("youtube_title") or s["headline"])[:90].rstrip() + " #Shorts",
            "youtube_description": f"{s['dek']}\n\nFull episode: {link}\n\n{cfg['show']['name']} is an "
                                   f"AI-generated daily newscast about real European news.{src}\n\n"
                                   f"#Shorts {_tags(cfg, s['hashtags'], 4)}",
        }
        caps[f"quote_{sid}"] = {
            "instagram": f"{s['flag']} {s['headline']}\n\n{s['dek']}\n\n🎧 Full episode on Spotify, link in bio.\n\n"
                         f"{disclosure}{src}\n\n{tags}",
            "facebook": f"“{s['quote']}”\n\n{s['dek']}\n\n🎧 {link}\n\n{disclosure}{src}",
        }
        caps[f"card_{sid}"] = caps[f"quote_{sid}"]
        pr = s.get("press")
        if pr:
            credit = f"Headline: {pr['outlet']}."
            comment = s.get("tiktok_line") or s["headline"]
            caps[f"headline_{sid}"] = {
                "instagram": f"{s['flag']} {comment}\n\n{s['dek']}\n\n🎧 Full episode on Spotify, link in bio.\n\n"
                             f"{credit} {disclosure}{src}\n\n{tags}",
                "facebook": f"{s['flag']} {comment}\n\n“{pr['title']}” ({pr['outlet']}): {pr['url']}\n\n"
                            f"{s['dek']}\n\n🎧 {link}\n\n{disclosure}{src}",
                "tiktok": f"{comment} {credit} Full episode: link in bio. {disclosure}{src} "
                          f"{_tags(cfg, s['hashtags'], 5)}"[:2150],
                "youtube_title": comment[:90].rstrip() + " #Shorts",
                "youtube_description": f"{s['dek']}\n\nHeadline shown: “{pr['title']}” ({pr['outlet']}) {pr['url']}\n\n"
                                       f"Full episode: {link}\n\n{cfg['show']['name']} is an AI-generated daily "
                                       f"newscast about real European news.{src}\n\n#Shorts {_tags(cfg, s['hashtags'], 4)}",
            }
    return caps


def to_markdown(caps: dict, plan: dict) -> str:
    out = ["# Captions", "",
           "Ready to paste. Turn on each platform's own AI-generated label as well.", ""]
    names = {"instagram": "Instagram", "facebook": "Facebook", "tiktok": "TikTok",
             "youtube_title": "YouTube title", "youtube_description": "YouTube description"}
    titles = {s["id"]: s["headline"] for s in plan["stories"]}
    for key, by_platform in caps.items():
        if key.startswith("card_"):
            continue
        kind, _, sid = key.partition("_")
        head = {"carousel": "Carousel (all stories)", "reel": "Audiogram reel", "quote": "Quote card", "headline": "Headline card", "video": "Headline video"}[kind]
        if sid:
            head += f" · story {sid}: {titles.get(int(sid), '')}"
        out += [f"## {head}", ""]
        for plat, text in by_platform.items():
            out += [f"**{names.get(plat, plat)}**", "", "```", text, "```", ""]
    return "\n".join(out)
