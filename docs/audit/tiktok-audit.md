# TikTok app review: ready-to-paste answers

Why: until TikTok audits the app, Content Posting API posts can only be private
("SELF_ONLY"). Review is free and usually takes a few days to two weeks.

Where: <https://developers.tiktok.com/> › Manage apps › your app › **Submit for review**.

| Field | Answer |
|---|---|
| App name | Euro on the Rocks Autopilot |
| Category | News |
| Platform | Web |
| Website URL | https://simonmiller71.github.io/euro-on-the-rocks-autopilot/ |
| Terms of service URL | https://simonmiller71.github.io/euro-on-the-rocks-autopilot/terms.html |
| Privacy policy URL | https://simonmiller71.github.io/euro-on-the-rocks-autopilot/privacy.html |
| Products | Login Kit, Content Posting API (Direct Post) |
| Scopes | `user.info.basic`, `video.publish` |

**App description**

> Euro on the Rocks Autopilot posts short clips from the Euro on the Rocks podcast, a
> daily AI-generated newscast about real European news, to the show's own TikTok account
> (@euro_on_the_rocks). Each day it creates one or two 25 to 50 second vertical clips of
> the episode's own audio with burned-in captions, and posts them with a caption, the
> episode link and an AI-generated disclosure.

**How each scope is used**

> `user.info.basic`: to confirm which account is connected and show its name before
> posting. `video.publish`: to post the show's own clips to its own account with Direct
> Post. Every post sets `is_aigc` to true and the caption says the content is
> AI-generated.

**Who uses the app**

> Only the account owner, on their own account. The app is not offered to other users.

**Demo video (required)** — record your screen for about 1 minute:

1. Show the TikTok login and consent screen for the app (the URL from `scripts/tiktok_token.py`).
2. Show a clip file and its caption from the daily Drive pack.
3. Show the autopilot posting it (GitHub › Actions › Autopilot run log) and the resulting
   post in the TikTok app, with the AI-generated label visible.

TikTok's UX rules for Direct Post (creator info, privacy choice, consent) assume a person
picks options before each post. For a single-owner tool, say so plainly in the notes:

> This is a single-account tool used by the account owner only. The owner set the
> privacy level, interaction settings and AI label once in the tool's configuration and
> consents to every post by keeping the scheduled job active. We query creator_info
> before every post and respect the privacy options it returns.

If TikTok rejects the review because Direct Post requires a per-post UI, keep TikTok on
the free in-app scheduler instead. Nothing else in the autopilot depends on it.
