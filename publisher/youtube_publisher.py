"""YouTube Data API v3 uploader with native scheduling and recording location."""

from __future__ import annotations

import logging
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from publisher.ai_metadata import FinalSocialMetadata
from publisher.config import AppConfig
from publisher.media_processor import VideoInfo

logger = logging.getLogger(__name__)

RETRIABLE_STATUS_CODES = {500, 502, 503, 504}


def upload_to_youtube(
    creds: Credentials,
    video_path: Path,
    video_info: VideoInfo,
    metadata: FinalSocialMetadata,
    config: AppConfig,
    scheduled_at_utc: datetime | None = None,
) -> dict[str, Any]:
    youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)
    now_utc = datetime.now(timezone.utc)

    status_body: dict[str, Any] = {
        "selfDeclaredMadeForKids": False,
    }
    if scheduled_at_utc and scheduled_at_utc > now_utc + timedelta(minutes=2):
        status_body["privacyStatus"] = "private"
        status_body["publishAt"] = scheduled_at_utc.astimezone(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    else:
        status_body["privacyStatus"] = config.youtube.default_privacy

    body: dict[str, Any] = {
        "snippet": {
            "title": metadata.youtube_title[:100],
            "description": metadata.youtube_description[:5000],
            "tags": metadata.youtube_tags[:30],
            "categoryId": config.youtube.category_id,
            "defaultLanguage": config.youtube.default_language,
        },
        "status": status_body,
    }

    recording_details: dict[str, Any] = {}
    if metadata.location_name:
        recording_details["locationDescription"] = metadata.location_name
    coords = video_info.gps_coords
    if (
        not coords
        and metadata.location_name.strip().lower() == config.default_location.strip().lower()
        and config.default_location_coords.latitude is not None
        and config.default_location_coords.longitude is not None
    ):
        coords = (
            config.default_location_coords.latitude,
            config.default_location_coords.longitude,
        )
    if coords:
        recording_details["location"] = {
            "latitude": coords[0],
            "longitude": coords[1],
        }
    if recording_details:
        body["recordingDetails"] = recording_details

    part = ",".join(body.keys())
    media = MediaFileUpload(
        str(video_path),
        mimetype="video/mp4",
        chunksize=8 * 1024 * 1024,
        resumable=True,
    )
    request = youtube.videos().insert(part=part, body=body, media_body=media)

    response: dict[str, Any] | None = None
    retry = 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                logger.info("YouTube upload progress: %d%%", int(status.progress() * 100))
        except HttpError as err:
            if err.resp.status in RETRIABLE_STATUS_CODES and retry < 5:
                retry += 1
                sleep_s = random.uniform(1.0, 2.0**retry)
                logger.warning("Transient YouTube HTTP %s; retrying in %.1fs", err.resp.status, sleep_s)
                time.sleep(sleep_s)
            else:
                raise

    video_id = str(response["id"])
    return {
        "video_id": video_id,
        "url": f"https://youtu.be/{video_id}",
        "privacy_status": status_body["privacyStatus"],
        "publish_at": status_body.get("publishAt"),
    }
