"""Google Drive access with an OAuth refresh token (Simon's own account).

A service account is not used on purpose: service accounts have no storage
quota on personal Google accounts, so they cannot upload into a My Drive folder.
"""
from __future__ import annotations

import io
import logging
import mimetypes
from pathlib import Path

from .config import secret

log = logging.getLogger(__name__)
FOLDER = "application/vnd.google-apps.folder"
SCOPES = ["https://www.googleapis.com/auth/drive"]


def _creds(refresh_secret: str, scopes: list[str]):
    from google.oauth2.credentials import Credentials
    return Credentials(
        None, refresh_token=secret(refresh_secret), token_uri="https://oauth2.googleapis.com/token",
        client_id=secret("GOOGLE_CLIENT_ID"), client_secret=secret("GOOGLE_CLIENT_SECRET"), scopes=scopes)


class Drive:
    def __init__(self):
        from googleapiclient.discovery import build
        self.svc = build("drive", "v3", credentials=_creds("GOOGLE_REFRESH_TOKEN", SCOPES),
                         cache_discovery=False)

    def list_children(self, folder_id: str, query: str = "") -> list[dict]:
        q = f"'{folder_id}' in parents and trashed = false" + (f" and {query}" if query else "")
        out, token = [], None
        while True:
            res = self.svc.files().list(q=q, fields="nextPageToken, files(id,name,mimeType,modifiedTime,size)",
                                        pageSize=200, pageToken=token, orderBy="name").execute()
            out += res.get("files", [])
            token = res.get("nextPageToken")
            if not token:
                return out

    def download(self, file_id: str, dest: Path | None = None) -> bytes | Path:
        from googleapiclient.http import MediaIoBaseDownload
        buf = io.FileIO(dest, "wb") if dest else io.BytesIO()
        dl = MediaIoBaseDownload(buf, self.svc.files().get_media(fileId=file_id), chunksize=8 * 1024 * 1024)
        done = False
        while not done:
            _, done = dl.next_chunk()
        if dest:
            buf.close()
            return dest
        return buf.getvalue()

    def ensure_folder(self, name: str, parent: str | None = None) -> str:
        q = f"name = '{name.replace(chr(39), chr(92) + chr(39))}' and mimeType = '{FOLDER}' and trashed = false"
        q += f" and '{parent}' in parents" if parent else " and 'root' in parents"
        found = self.svc.files().list(q=q, fields="files(id)").execute().get("files", [])
        if found:
            return found[0]["id"]
        meta = {"name": name, "mimeType": FOLDER, "parents": [parent] if parent else []}
        return self.svc.files().create(body=meta, fields="id").execute()["id"]

    def upload(self, path: Path, parent: str) -> str:
        from googleapiclient.http import MediaFileUpload
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        existing = self.list_children(parent, f"name = '{path.name}'")
        media = MediaFileUpload(str(path), mimetype=mime, resumable=path.stat().st_size > 5_000_000)
        if existing:
            return self.svc.files().update(fileId=existing[0]["id"], media_body=media).execute()["id"]
        return self.svc.files().create(body={"name": path.name, "parents": [parent]}, media_body=media,
                                       fields="id").execute()["id"]

    def folder_link(self, folder_id: str) -> str:
        return f"https://drive.google.com/drive/folders/{folder_id}"
