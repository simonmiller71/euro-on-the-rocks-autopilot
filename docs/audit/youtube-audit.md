# YouTube API audit: ready-to-paste answers

Why: videos uploaded through the YouTube Data API by an unverified project are locked to
private. Google lifts that after an audit of the API client. It's free.

Form: **YouTube API Services – Audit and Quota Extension Form**
<https://support.google.com/youtube/contact/yt_api_form>
Choose: "I want to have my API client audited (to make uploads public)".

| Field | Answer |
|---|---|
| Organisation / developer name | Euro on the Rocks (independent podcast) |
| Website | https://simonmiller71.github.io/euro-on-the-rocks-autopilot/ |
| Privacy policy URL | https://simonmiller71.github.io/euro-on-the-rocks-autopilot/privacy.html |
| Terms of service URL | https://simonmiller71.github.io/euro-on-the-rocks-autopilot/terms.html |
| Google Cloud project number | 475883374097 |
| API client type | Internal tool, server-side scheduled job (no end-user UI) |
| Number of users | 1 (the channel owner) |
| Channels it uploads to | Only the Euro on the Rocks channel: https://www.youtube.com/@euro_on_the_rocks (channel ID UCOm_ghtzOtrRofaavF9eL7Q) |
| API services used | YouTube Data API v3: `videos.insert` only |
| Daily quota needed | Default is enough (4 uploads a day) |

**Describe your API client and how it uses YouTube API Services**

> Euro on the Rocks Autopilot is a private, server-side tool run by the owner of the
> Euro on the Rocks podcast, a daily AI-generated newscast about real European news.
> Once a day it turns the new episode into four short vertical videos (18 to 30 seconds
> of the episode's own audio, with captions or the news headline being discussed) and
> uploads them as YouTube Shorts to the show's own channel with `videos.insert`. Every upload sets
> `containsSyntheticMedia: true` and says in the description that the show is
> AI-generated. The tool does not read, store or display any YouTube data, has no other
> users, and only acts on the owner's channel using the owner's own OAuth consent. Code:
> https://github.com/simonmiller71/euro-on-the-rocks-autopilot

**How do users authorise / what data is stored?**

> The channel owner authorises once with Google OAuth (scope `youtube.upload`). The
> refresh token is stored encrypted as a GitHub Actions secret. No YouTube data is stored.

Attach if asked: a screenshot of a private Short uploaded by the tool, and a screenshot of
the OAuth consent screen.
