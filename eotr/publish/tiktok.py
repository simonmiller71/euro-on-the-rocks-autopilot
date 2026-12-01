"""TikTok Content Posting API (Direct Post), free.

Until TikTok audits the app, posts can only be SELF_ONLY (private). After
approval set platforms.tiktok.privacy to PUBLIC_TO_EVERYONE.
Needs: TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET, TIKTOK_REFRESH_TOKEN
(scopes: user.info.basic, video.publish). Refresh tokens last 365 days.
"""
from __future__ import annotations

import logging
import math
import time
from pathlib import Path

import requests

from ..config import secret

log = logging.getLogger(__name__)
API = "https://open.tiktokapis.com/v2"
CHUNK = 10 * 1024 * 1024


class TikTokError(RuntimeError):
    pass


def ready() -> bool:
    return bool(secret("TIKTOK_CLIENT_KEY") and secret("TIKTOK_CLIENT_SECRET") and secret("TIKTOK_REFRESH_TOKEN"))


def _access_token() -> str:
    r = requests.post(f"{API}/oauth/token/", timeout=60, data={
        "client_key": secret("TIKTOK_CLIENT_KEY"), "client_secret": secret("TIKTOK_CLIENT_SECRET"),
        "grant_type": "refresh_token", "refresh_token": secret("TIKTOK_REFRESH_TOKEN")})
    data = r.json()
    if "access_token" not in data:
        raise TikTokError(f"token refresh failed: {data}")
    return data["access_token"]


def _post(token: str, path: str, body: dict) -> dict:
    r = requests.post(f"{API}{path}", json=body, timeout=120, headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"})
    data = r.json()
    if data.get("error", {}).get("code", "ok") != "ok":
        raise TikTokError(f"{path}: {data['error']}")
    return data.get("data", {})


def post_video(video: Path, caption: str, privacy: str = "SELF_ONLY") -> str:
    token = _access_token()
    info = _post(token, "/post/publish/creator_info/query/", {})
    allowed = info.get("privacy_level_options") or []
    if allowed and privacy not in allowed:
        log.warning("TikTok privacy %s not allowed (%s); using SELF_ONLY", privacy, allowed)
        privacy = "SELF_ONLY"
    size = video.stat().st_size
    chunk = size if size <= CHUNK else CHUNK
    count = max(1, math.floor(size / chunk))
    init = _post(token, "/post/publish/video/init/", {
        "post_info": {"title": caption[:2200], "privacy_level": privacy, "disable_duet": False,
                      "disable_comment": False, "disable_stitch": False, "is_aigc": True},
        "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk,
                        "total_chunk_count": count}})
    with open(video, "rb") as f:
        for i in range(count):
            start = i * chunk
            end = size - 1 if i == count - 1 else start + chunk - 1
            f.seek(start)
            payload = f.read(end - start + 1)
            r = requests.put(init["upload_url"], data=payload, timeout=600, headers={
                "Content-Type": "video/mp4", "Content-Length": str(len(payload)),
                "Content-Range": f"bytes {start}-{end}/{size}"})
            if r.status_code not in (200, 201, 206):
                raise TikTokError(f"chunk {i}: {r.status_code} {r.text[:300]}")
    pid = init["publish_id"]
    for _ in range(60):
        st = _post(token, "/post/publish/status/fetch/", {"publish_id": pid})
        if st.get("status") in ("PUBLISH_COMPLETE", "SEND_TO_USER_INBOX"):
            return pid
        if st.get("status") == "FAILED":
            raise TikTokError(f"publish failed: {st.get('fail_reason')}")
        time.sleep(5)
    return pid
