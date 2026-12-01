# Setup

About 45 minutes in total, once. Everything here is free. Never paste a password or
token into a chat: each value goes into **GitHub › this repo › Settings › Secrets and
variables › Actions › New repository secret**, under the exact name shown in `CODE`.

The autopilot works with whatever is set up so far. Steps 1 to 3 already give you a daily
pack in Drive. Each later step switches on another platform.

---

## 1. Repo basics (2 min)

1. Settings › General: the repo must be **Public**. That keeps GitHub Actions free and
   unlimited, and lets Instagram fetch the images. No secret is ever stored in the code.
2. Settings › Pages: Source **Deploy from a branch**, branch `main`, folder `/docs`, Save.
   This publishes the privacy and terms pages that Google and TikTok ask for:
   `https://simonmiller71.github.io/euro-on-the-rocks-autopilot/privacy.html`

## 2. Gemini key, for fact-checks and captions (2 min)

1. Open <https://aistudio.google.com/apikey>, sign in, click **Create API key**.
2. Save it as `GEMINI_API_KEY`.

The free tier is enough: the autopilot makes about 3 calls a day. Without this key the
pack is still built, but every post is held because nothing was fact-checked.

## 3. Google Drive access (15 min)

This lets the autopilot read the transcript and save the daily pack in your Drive.

1. Open <https://console.cloud.google.com/projectcreate>, name it `eotr-autopilot`, Create.
2. Enable two APIs in that project (click each, then **Enable**):
   - <https://console.cloud.google.com/apis/library/drive.googleapis.com>
   - <https://console.cloud.google.com/apis/library/youtube.googleapis.com>
3. **OAuth consent screen** (<https://console.cloud.google.com/auth/overview>): Get started,
   app name `Euro on the Rocks Autopilot`, your email, audience **External**, Create.
   Then under **Audience** click **Publish app** and confirm. This matters: in "Testing" mode
   Google expires the login after 7 days.
4. **Clients** (<https://console.cloud.google.com/auth/clients>): Create client, type
   **Web application**, and under Authorised redirect URIs add
   `https://developers.google.com/oauthplayground`. Create.
   Save the Client ID as `GOOGLE_CLIENT_ID` and the Client secret as `GOOGLE_CLIENT_SECRET`.
5. Get the Drive login token:
   1. Open <https://developers.google.com/oauthplayground>.
   2. Click the gear (top right), tick **Use your own OAuth credentials**, paste the same
      Client ID and secret.
   3. In the box "Input your own scopes" type `https://www.googleapis.com/auth/drive` and
      click **Authorize APIs**. Sign in with the Google account that owns the transcripts
      folder. Google warns that the app is unverified: click **Advanced › Go to … (unsafe)**.
      That warning is expected for a private app.
   4. Click **Exchange authorization code for tokens**. Save the **Refresh token** as
      `GOOGLE_REFRESH_TOKEN`.

## 4. Instagram and Facebook (15 min)

Needs: the Instagram account set to **Professional** (Business or Creator) and linked to
the show's Facebook Page (Instagram app › Settings › Accounts Center, or the Page's
settings › Linked accounts).

1. Open <https://developers.facebook.com/apps/creation/>, create an app, use case
   **Other** › type **Business**. Name it `Euro on the Rocks Autopilot`. Leave the app in
   Development mode: that works for your own accounts with no review.
2. Open the **Graph API Explorer** (<https://developers.facebook.com/tools/explorer/>).
   Pick your app at the top right. Under Permissions add: `pages_show_list`,
   `pages_read_engagement`, `pages_manage_posts`, `instagram_basic`,
   `instagram_content_publish`, `business_management`. Click **Generate Access Token**
   and allow everything for the show's Page and Instagram account.
3. Click the little ⓘ next to the token › **Open in Access Token Tool** › **Extend Access
   Token**. Copy the new long-lived token.
4. Back in the Explorer, paste that long-lived token in the token box, and run
   `GET me/accounts`. In the result, find the show's Page:
   - its `id` › save as `META_PAGE_ID`
   - its `access_token` › save as `META_PAGE_TOKEN` (this one does not expire)
5. Run `GET <the page id>?fields=instagram_business_account`. Save the `id` inside as
   `META_IG_USER_ID`.

## 5. Episode audio, for the audiogram reels (done: feed URL is in config.yaml)

Either one works:
- In Spotify for Creators: Settings › Availability › **RSS distribution**, copy the feed
  URL, save it as `RSS_FEED_URL`.
- Or drop the episode MP3 into the transcripts folder, named like the transcript
  (`01_12_2026_episode.mp3`).

Without audio, reels are replaced by the vertical image card.

## 6. Switch it on

1. Repo › **Actions** tab › enable workflows if asked.
2. Click **Autopilot › Run workflow** once to test. After it finishes, open `STATUS.md` in
   the repo: it shows each post and whether it was published, held or failed.
3. From then on it runs every hour by itself. A new transcript is picked up within the
   hour, and posts go out at the times in `config.yaml` (Paris time).

To try it on an older episode, set `start_date` in `config.yaml` to that day.

---

## Later: YouTube Shorts (5 min now, public after Google's audit)

1. In the OAuth Playground (step 3.5), sign out, then authorise the scope
   `https://www.googleapis.com/auth/youtube.upload` while signed in as the Google account
   that owns the YouTube channel. Save the refresh token as `YOUTUBE_REFRESH_TOKEN`.
2. Shorts upload as **private** until Google approves the app. Submit
   `docs/audit/youtube-audit.md` through the form linked there.
3. Once approved, set `youtube: {enabled: true, privacy: public}` in `config.yaml`.

Until then: open YouTube Studio › Content, and schedule the private Shorts as public.

## Later: TikTok (after TikTok's app review)

1. <https://developers.tiktok.com/> › Manage apps › Connect an app. Use the Pages URLs from
   step 1 for website, privacy and terms. Add products **Login Kit** and **Content
   Posting API** (Direct Post on), scopes `user.info.basic` and `video.publish`.
   Redirect URI: `https://simonmiller71.github.io/euro-on-the-rocks-autopilot/`.
2. Submit the review with `docs/audit/tiktok-audit.md`.
3. After approval, run `python scripts/tiktok_token.py` on your computer once and save the
   three values it prints as `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`,
   `TIKTOK_REFRESH_TOKEN`. Then set `tiktok: {enabled: true, privacy: PUBLIC_TO_EVERYONE}`.
   The refresh token lasts a year; repeat this step yearly.

Until then: the reels are in the daily Drive pack. Upload them in the TikTok app or at
<https://www.tiktok.com/tiktokstudio/upload> and use its free scheduler (up to 10 days
ahead). Turn on the "AI-generated content" switch for each post.
