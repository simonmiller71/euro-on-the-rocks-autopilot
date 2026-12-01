"""YouTube Shorts upload via the YouTube Data API v3 (free quota).

Until the API project passes Google's audit, uploads from an unverified app are
locked to private. Set platforms.youtube.privacy to "public" after approval.
Needs: GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN.
"""
from __future__ import annotations

import logging
from pathlib import Path

from ..config import secret
from ..drive import _creds

log = logging.getLogger(__name__)
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def ready() -> bool:
    return bool(secret("YOUTUBE_REFRESH_TOKEN") and secret("GOOGLE_CLIENT_ID"))


def upload_short(video: Path, title: str, description: str, tags: list[str], privacy: str = "private") -> str:
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    yt = build("youtube", "v3", credentials=_creds("YOUTUBE_REFRESH_TOKEN", SCOPES), cache_discovery=False)
    body = {
        "snippet": {"title": title[:100], "description": description[:4900],
                    "tags": [t.lstrip("#") for t in tags][:15], "categoryId": "25"},  # News & Politics
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False,
                   "containsSyntheticMedia": True},
    }
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(str(video), mimetype="video/mp4", resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]
