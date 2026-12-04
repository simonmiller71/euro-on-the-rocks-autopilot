"""Instagram + Facebook Page publishing through the Meta Graph API (free).

Needs: META_PAGE_ID, META_PAGE_TOKEN (a never-expiring Page token), META_IG_USER_ID.
Images are passed to Instagram as public URLs (hosted on the repo's media
branch). Reels are uploaded directly with Instagram's resumable upload.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

import requests

from ..config import secret

log = logging.getLogger(__name__)


class MetaError(RuntimeError):
    pass


class Meta:
    def __init__(self, version: str = "v24.0"):
        self.v = version
        self.page_id = secret("META_PAGE_ID")
        self.ig_id = secret("META_IG_USER_ID")
        self.token = secret("META_PAGE_TOKEN")
        self.base = f"https://graph.facebook.com/{version}"

    @property
    def ig_ready(self) -> bool:
        return bool(self.ig_id and self.token)

    @property
    def fb_ready(self) -> bool:
        return bool(self.page_id and self.token)

    _page_token: str | None = None

    def page_token(self) -> str:
        """Facebook Page posts need a Page token. If the saved token is a user token,
        swap it for the Page's own token (never expires if the user token is long-lived)."""
        if self._page_token:
            return self._page_token
        try:
            me = self._req("GET", "me", params={"fields": "id,name"})
            if me.get("id") == self.page_id:
                log.info("META_PAGE_TOKEN is a Page token for %s", me.get("name"))
                self._page_token = self.token
            else:
                log.info("META_PAGE_TOKEN is a user token (%s); fetching the Page token", me.get("name"))
                res = self._req("GET", self.page_id, params={"fields": "access_token,name"})
                self._page_token = res["access_token"]
                log.info("Got the Page token for %s", res.get("name"))
        except (MetaError, KeyError) as e:
            log.warning("Could not get a Page token: %s", e)
            self._page_token = self.token
        return self._page_token

    def _req(self, method: str, path: str, base: str | None = None, **kw) -> dict:
        url = path if path.startswith("http") else f"{base or self.base}/{path.lstrip('/')}"
        params = kw.pop("params", {})
        params.setdefault("access_token", self.token)
        r = requests.request(method, url, params=params, timeout=300, **kw)
        try:
            data = r.json()
        except ValueError:
            data = {"raw": r.text[:500]}
        if r.status_code >= 400 or "error" in data:
            raise MetaError(f"{method} {path}: {r.status_code} {str(data.get('error', data))[:500]}")
        return data

    # ---------------- Instagram ----------------
    def _wait_container(self, cid: str, timeout: int = 600):
        t0 = time.time()
        while time.time() - t0 < timeout:
            st = self._req("GET", cid, params={"fields": "status_code,status"})
            code = st.get("status_code")
            if code == "FINISHED":
                return
            if code in ("ERROR", "EXPIRED"):
                raise MetaError(f"container {cid} {code}: {st.get('status')}")
            time.sleep(6)
        raise MetaError(f"container {cid} not ready after {timeout}s")

    def _ig_publish(self, cid: str) -> str:
        self._wait_container(cid)
        res = self._req("POST", f"{self.ig_id}/media_publish", params={"creation_id": cid})
        return res["id"]

    def ig_image(self, image_url: str, caption: str) -> str:
        c = self._req("POST", f"{self.ig_id}/media", params={"image_url": image_url, "caption": caption})
        return self._ig_publish(c["id"])

    def ig_carousel(self, image_urls: list[str], caption: str) -> str:
        children = []
        for u in image_urls[:10]:
            c = self._req("POST", f"{self.ig_id}/media", params={"image_url": u, "is_carousel_item": "true"})
            children.append(c["id"])
        for ch in children:
            self._wait_container(ch)
        c = self._req("POST", f"{self.ig_id}/media", params={
            "media_type": "CAROUSEL", "children": ",".join(children), "caption": caption})
        return self._ig_publish(c["id"])

    def ig_reel(self, video: Path, caption: str, cover_url: str | None = None) -> str:
        params = {"media_type": "REELS", "upload_type": "resumable", "caption": caption,
                  "share_to_feed": "true"}
        if cover_url:
            params["cover_url"] = cover_url
        c = self._req("POST", f"{self.ig_id}/media", params=params)
        size = video.stat().st_size
        upload_uri = c.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{self.v}/{c['id']}"
        with open(video, "rb") as f:
            r = requests.post(upload_uri, data=f, timeout=600, headers={
                "Authorization": f"OAuth {self.token}", "offset": "0", "file_size": str(size)})
        if r.status_code >= 400:
            raise MetaError(f"reel upload: {r.status_code} {r.text[:400]}")
        return self._ig_publish(c["id"])

    def permalink(self, platform: str, media_id: str) -> str:
        try:
            if platform == "instagram":
                return self._req("GET", media_id, params={"fields": "permalink"}).get("permalink", "")
            if platform == "facebook":
                return f"https://www.facebook.com/{media_id}"
            if platform == "youtube":
                return f"https://youtube.com/shorts/{media_id}"
        except MetaError as e:
            log.warning("No permalink for %s: %s", media_id, e)
        return ""

    def token_info(self) -> str:
        try:
            d = self._req("GET", "debug_token", params={"input_token": self.token}).get("data", {})
        except MetaError as e:
            return f"could not inspect token: {e}"
        import datetime as _dt
        exp = d.get("expires_at", 0)
        when = "never" if not exp else _dt.datetime.fromtimestamp(exp, _dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        return f"type={d.get('type')} valid={d.get('is_valid')} expires={when} scopes={','.join(d.get('scopes', []))}"

    # ---------------- Facebook Page ----------------
    def _fb(self, method: str, path: str, **kw) -> dict:
        kw.setdefault("params", {})["access_token"] = self.page_token()
        return self._req(method, path, **kw)

    def fb_photos(self, images: list[Path], message: str) -> str:
        if len(images) == 1:
            with open(images[0], "rb") as f:
                return self._fb("POST", f"{self.page_id}/photos", params={"message": message},
                                 files={"source": (images[0].name, f, "image/png")})["id"]
        ids = []
        for img in images:  # upload unpublished, then attach all to one feed post
            with open(img, "rb") as f:
                res = self._fb("POST", f"{self.page_id}/photos", params={"published": "false"},
                                files={"source": (img.name, f, "image/png")})
            ids.append(res["id"])
        data = {"message": message}
        for i, pid in enumerate(ids):
            data[f"attached_media[{i}]"] = f'{{"media_fbid":"{pid}"}}'
        return self._fb("POST", f"{self.page_id}/feed", data=data)["id"]

    def fb_video(self, video: Path, description: str, title: str = "") -> str:
        with open(video, "rb") as f:
            res = self._fb("POST", f"{self.page_id}/videos",
                            base=f"https://graph-video.facebook.com/{self.v}",
                            data={"description": description, "title": title[:250]},
                            files={"source": (video.name, f, "video/mp4")})
        return res["id"]
