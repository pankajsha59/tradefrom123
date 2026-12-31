"""Google Drive folder management, video downloads, and private state storage."""

from __future__ import annotations

import io
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload

from publisher.config import SecretsConfig

logger = logging.getLogger(__name__)

FOLDER_MIME = "application/vnd.google-apps.folder"
SHEET_MIME = "application/vnd.google-apps.spreadsheet"
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}


@dataclass
class DriveFolders:
    root_id: str
    to_post_id: str
    posted_id: str
    failed_id: str
    state_id: str


@dataclass
class DriveFileItem:
    id: str
    name: str
    mime_type: str
    size: int
    parents: list[str]


def build_google_credentials(secrets: SecretsConfig) -> Credentials:
    if not secrets.has_google_oauth():
        raise ValueError(
            "Missing GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, or GOOGLE_REFRESH_TOKEN."
        )
    creds = Credentials(
        token=None,
        refresh_token=secrets.google_refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=secrets.google_client_id,
        client_secret=secrets.google_client_secret,
    )
    creds.refresh(Request())
    return creds


class DriveClient:
    def __init__(self, creds: Credentials) -> None:
        self.creds = creds
        self.service = build("drive", "v3", credentials=creds, cache_discovery=False)

    def _find_child(self, name: str, parent_id: str | None = None, mime_type: str | None = None) -> dict[str, Any] | None:
        escaped = name.replace("'", "\\'")
        q_parts = [f"name = '{escaped}'", "trashed = false"]
        if parent_id:
            q_parts.append(f"'{parent_id}' in parents")
        else:
            q_parts.append("'root' in parents")
        if mime_type:
            q_parts.append(f"mimeType = '{mime_type}'")

        resp = (
            self.service.files()
            .list(q=" and ".join(q_parts), fields="files(id, name, mimeType, size, parents)", pageSize=5)
            .execute()
        )
        files = resp.get("files", [])
        return files[0] if files else None

    def ensure_folder(self, name: str, parent_id: str | None = None) -> str:
        existing = self._find_child(name, parent_id=parent_id, mime_type=FOLDER_MIME)
        if existing:
            return str(existing["id"])
        meta: dict[str, Any] = {"name": name, "mimeType": FOLDER_MIME}
        if parent_id:
            meta["parents"] = [parent_id]
        created = self.service.files().create(body=meta, fields="id").execute()
        logger.info("Created Google Drive folder '%s' (%s)", name, created["id"])
        return str(created["id"])

    def ensure_workspace(self, root_name: str = "TradeFrom123_AutoPost") -> DriveFolders:
        root_id = self.ensure_folder(root_name)
        to_post_id = self.ensure_folder("To_Post", parent_id=root_id)
        posted_id = self.ensure_folder("Posted", parent_id=root_id)
        failed_id = self.ensure_folder("Failed", parent_id=root_id)
        state_id = self.ensure_folder(".state", parent_id=root_id)
        return DriveFolders(
            root_id=root_id,
            to_post_id=to_post_id,
            posted_id=posted_id,
            failed_id=failed_id,
            state_id=state_id,
        )

    def list_folder_files(self, folder_id: str) -> list[DriveFileItem]:
        items: list[DriveFileItem] = []
        page_token: str | None = None
        while True:
            resp = (
                self.service.files()
                .list(
                    q=f"'{folder_id}' in parents and trashed = false and mimeType != '{FOLDER_MIME}'",
                    fields="nextPageToken, files(id, name, mimeType, size, parents)",
                    pageSize=100,
                    pageToken=page_token,
                    orderBy="createdTime asc",
                )
                .execute()
            )
            for f in resp.get("files", []):
                items.append(
                    DriveFileItem(
                        id=str(f["id"]),
                        name=str(f["name"]),
                        mime_type=str(f.get("mimeType", "")),
                        size=int(f.get("size") or 0),
                        parents=[str(p) for p in f.get("parents", [])],
                    )
                )
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return items

    def get_file_meta(self, file_id: str) -> DriveFileItem:
        f = (
            self.service.files()
            .get(fileId=file_id, fields="id, name, mimeType, size, parents")
            .execute()
        )
        return DriveFileItem(
            id=str(f["id"]),
            name=str(f["name"]),
            mime_type=str(f.get("mimeType", "")),
            size=int(f.get("size") or 0),
            parents=[str(p) for p in f.get("parents", [])],
        )

    def is_video_file(self, item: DriveFileItem) -> bool:
        if item.mime_type.startswith("video/"):
            return True
        return Path(item.name).suffix.lower() in VIDEO_EXTENSIONS

    def download_file(self, file_id: str, dest_path: Path) -> Path:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        request = self.service.files().get_media(fileId=file_id)
        with dest_path.open("wb") as fh:
            downloader = MediaIoBaseDownload(fh, request, chunksize=10 * 1024 * 1024)
            done = False
            while not done:
                status, done = downloader.next_chunk()
                if status:
                    logger.debug("Download progress: %d%%", int(status.progress() * 100))
        return dest_path

    def read_text_file(self, file_id: str) -> str:
        request = self.service.files().get_media(fileId=file_id)
        buf = io.BytesIO()
        downloader = MediaIoBaseDownload(buf, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        return buf.getvalue().decode("utf-8", errors="replace")

    def read_json_state(self, state_folder_id: str, state_filename: str) -> dict[str, Any] | None:
        item = self._find_child(state_filename, parent_id=state_folder_id)
        if not item:
            return None
        try:
            return json.loads(self.read_text_file(str(item["id"])))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Corrupt state file %s: %s", state_filename, exc)
            return None

    def write_json_state(
        self, state_folder_id: str, state_filename: str, payload: dict[str, Any]
    ) -> str:
        raw = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
        media = MediaIoBaseUpload(io.BytesIO(raw), mimetype="application/json", resumable=False)
        existing = self._find_child(state_filename, parent_id=state_folder_id)
        if existing:
            updated = (
                self.service.files()
                .update(fileId=str(existing["id"]), media_body=media, fields="id")
                .execute()
            )
            return str(updated["id"])

        created = (
            self.service.files()
            .create(
                body={"name": state_filename, "parents": [state_folder_id]},
                media_body=media,
                fields="id",
            )
            .execute()
        )
        return str(created["id"])

    def move_file(self, file_id: str, target_folder_id: str) -> None:
        meta = self.service.files().get(fileId=file_id, fields="parents").execute()
        previous_parents = ",".join(meta.get("parents", []))
        self.service.files().update(
            fileId=file_id,
            addParents=target_folder_id,
            removeParents=previous_parents,
            fields="id, parents",
        ).execute()

    def load_schedule_sheet_rows(
        self, root_folder_id: str, sheet_name: str = "TradeFrom123_Schedule"
    ) -> dict[str, dict[str, str]]:
        """Optionally load rows from a Google Sheet inside root_folder_id keyed by filename or ID."""
        sheet_file = self._find_child(sheet_name, parent_id=root_folder_id, mime_type=SHEET_MIME)
        if not sheet_file:
            return {}
        try:
            sheets = build("sheets", "v4", credentials=self.creds, cache_discovery=False)
            res = (
                sheets.spreadsheets()
                .values()
                .get(spreadsheetId=str(sheet_file["id"]), range="A1:Z500")
                .execute()
            )
            rows = res.get("values", [])
            if len(rows) < 2:
                return {}
            headers = [str(h).strip().lower().replace(" ", "_") for h in rows[0]]
            mapping: dict[str, dict[str, str]] = {}
            for row in rows[1:]:
                record = {
                    headers[i]: str(row[i]).strip() if i < len(row) else ""
                    for i in range(len(headers))
                }
                key_id = record.get("drive_file_id") or record.get("file_id")
                key_name = record.get("file_name") or record.get("filename")
                if key_id:
                    mapping[key_id] = record
                if key_name:
                    mapping[key_name] = record
            return mapping
        except Exception as exc:  # noqa: BLE001
            logger.debug("Optional schedule sheet lookup skipped: %s", exc)
            return {}
