"""Meta Graph API publisher for Facebook Pages (Reels & Videos) and Instagram Reels."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

from publisher.ai_metadata import FinalSocialMetadata
from publisher.config import AppConfig, SecretsConfig
from publisher.media_processor import VideoInfo

logger = logging.getLogger(__name__)


@dataclass
class MetaTargets:
    graph_version: str
    page_id: str
    page_token: str
    ig_user_id: str
    ig_token: str
    lookup_token: str


class MetaAPIError(RuntimeError):
    """Raised when Meta Graph API returns an error payload."""


def _graph_request(
    method: str,
    url: str,
    *,
    timeout: int = 120,
    **kwargs: Any,
) -> dict[str, Any]:
    resp = requests.request(method, url, timeout=timeout, **kwargs)
    try:
        data = resp.json()
    except ValueError:
        data = {"raw_text": resp.text}

    if not resp.ok or (isinstance(data, dict) and "error" in data):
        raise MetaAPIError(f"Meta API error ({resp.status_code}) on {url}: {data}")
    if not isinstance(data, dict):
        return {"data": data}
    return data


def resolve_meta_targets(secrets: SecretsConfig) -> MetaTargets:
    base_token = secrets.effective_meta_token()
    if not base_token:
        raise ValueError("Missing META_ACCESS_TOKEN or META_PAGE_TOKEN.")

    ver = secrets.meta_graph_version
    graph_base = f"https://graph.facebook.com/{ver}"

    page_id = secrets.meta_page_id
    page_token = secrets.meta_page_token
    ig_user_id = secrets.meta_ig_user_id

    if not page_id or not page_token or not ig_user_id:
        try:
            accounts = _graph_request(
                "GET",
                f"{graph_base}/me/accounts",
                params={
                    "fields": "id,name,access_token,instagram_business_account",
                    "access_token": base_token,
                },
                timeout=30,
            ).get("data", [])
        except MetaAPIError:
            accounts = []

        if accounts:
            chosen = None
            if page_id:
                chosen = next((a for a in accounts if str(a.get("id")) == page_id), None)
            if not chosen:
                chosen = accounts[0]
            page_id = page_id or str(chosen.get("id", ""))
            page_token = page_token or str(chosen.get("access_token", ""))
            ig_obj = chosen.get("instagram_business_account") or {}
            ig_user_id = ig_user_id or str(ig_obj.get("id", ""))

    # Handle case where base_token is already a Page Access Token
    if not page_id:
        me = _graph_request(
            "GET",
            f"{graph_base}/me",
            params={
                "fields": "id,name,instagram_business_account",
                "access_token": base_token,
            },
            timeout=30,
        )
        page_id = str(me.get("id", ""))
        page_token = page_token or base_token
        ig_obj = me.get("instagram_business_account") or {}
        ig_user_id = ig_user_id or str(ig_obj.get("id", ""))

    if page_id and not ig_user_id:
        try:
            page_info = _graph_request(
                "GET",
                f"{graph_base}/{page_id}",
                params={
                    "fields": "instagram_business_account",
                    "access_token": page_token or base_token,
                },
                timeout=30,
            )
            ig_user_id = str((page_info.get("instagram_business_account") or {}).get("id", ""))
        except MetaAPIError as exc:
            logger.warning("Could not query instagram_business_account on page %s: %s", page_id, exc)

    page_token = page_token or base_token
    ig_token = secrets.meta_access_token or page_token
    lookup_token = secrets.meta_access_token or page_token

    return MetaTargets(
        graph_version=ver,
        page_id=page_id,
        page_token=page_token,
        ig_user_id=ig_user_id,
        ig_token=ig_token,
        lookup_token=lookup_token,
    )


def resolve_meta_place_id(
    location_name: str,
    targets: MetaTargets,
    explicit_place_id: str = "",
) -> str | None:
    if explicit_place_id:
        return explicit_place_id
    if not location_name.strip():
        return None

    url = f"https://graph.facebook.com/{targets.graph_version}/pages/search"
    try:
        res = _graph_request(
            "GET",
            url,
            params={
                "q": location_name.strip(),
                "fields": "id,name,location",
                "limit": 5,
                "access_token": targets.lookup_token,
            },
            timeout=20,
        )
        for item in res.get("data", []):
            loc = item.get("location") or {}
            if loc.get("latitude") is not None and loc.get("longitude") is not None:
                return str(item["id"])
    except MetaAPIError as exc:
        logger.info("Meta place search unavailable (%s); continuing without location_id.", exc)
    return None


def publish_facebook_reel(
    targets: MetaTargets,
    video_path: Path,
    metadata: FinalSocialMetadata,
    place_id: str | None = None,
    scheduled_at_utc: datetime | None = None,
    allow_native_schedule: bool = False,
) -> dict[str, Any]:
    if not targets.page_id:
        raise MetaAPIError("Facebook Page ID could not be resolved.")

    graph_base = f"https://graph.facebook.com/{targets.graph_version}"
    start_res = _graph_request(
        "POST",
        f"{graph_base}/{targets.page_id}/video_reels",
        data={
            "upload_phase": "start",
            "access_token": targets.page_token,
        },
        timeout=60,
    )
    video_id = str(start_res["video_id"])
    upload_url = str(
        start_res.get("upload_url")
        or f"https://rupload.facebook.com/video-upload/{targets.graph_version}/{video_id}"
    )

    file_size = video_path.stat().st_size
    with video_path.open("rb") as fh:
        _graph_request(
            "POST",
            upload_url,
            headers={
                "Authorization": f"OAuth {targets.page_token}",
                "offset": "0",
                "file_size": str(file_size),
            },
            data=fh,
            timeout=600,
        )

    finish_data: dict[str, Any] = {
        "upload_phase": "finish",
        "video_id": video_id,
        "title": metadata.facebook_title[:255],
        "description": metadata.facebook_caption,
        "access_token": targets.page_token,
    }
    now_utc = datetime.now(timezone.utc)
    if (
        allow_native_schedule
        and scheduled_at_utc
        and now_utc + timedelta(minutes=11) <= scheduled_at_utc <= now_utc + timedelta(days=29)
    ):
        finish_data["video_state"] = "SCHEDULED"
        finish_data["scheduled_publish_time"] = str(int(scheduled_at_utc.timestamp()))
    else:
        finish_data["video_state"] = "PUBLISHED"

    if place_id:
        finish_data["place"] = place_id

    finish_res = _graph_request(
        "POST",
        f"{graph_base}/{targets.page_id}/video_reels",
        data=finish_data,
        timeout=120,
    )

    # Poll briefly so Meta finishes processing
    for _ in range(12):
        status_res = _graph_request(
            "GET",
            f"{graph_base}/{video_id}",
            params={"fields": "status", "access_token": targets.page_token},
            timeout=30,
        )
        phase = ((status_res.get("status") or {}).get("publishing_phase") or {}).get("status")
        if phase == "complete":
            break
        if phase == "error":
            raise MetaAPIError(f"Facebook Reel processing failed: {status_res}")
        time.sleep(5)

    return {
        "mode": "reel",
        "video_id": video_id,
        "video_state": finish_data["video_state"],
        "url": f"https://www.facebook.com/reel/{video_id}",
        "raw": finish_res,
    }


def publish_facebook_video(
    targets: MetaTargets,
    video_path: Path,
    metadata: FinalSocialMetadata,
    place_id: str | None = None,
    scheduled_at_utc: datetime | None = None,
    allow_native_schedule: bool = True,
) -> dict[str, Any]:
    if not targets.page_id:
        raise MetaAPIError("Facebook Page ID could not be resolved.")

    graph_video_base = f"https://graph-video.facebook.com/{targets.graph_version}"
    file_size = video_path.stat().st_size

    start_res = _graph_request(
        "POST",
        f"{graph_video_base}/{targets.page_id}/videos",
        data={
            "upload_phase": "start",
            "file_size": str(file_size),
            "access_token": targets.page_token,
        },
        timeout=60,
    )
    upload_session_id = str(start_res["upload_session_id"])
    video_id = str(start_res["video_id"])
    start_offset = int(start_res["start_offset"])
    end_offset = int(start_res["end_offset"])

    with video_path.open("rb") as fh:
        while start_offset < end_offset:
            fh.seek(start_offset)
            chunk = fh.read(end_offset - start_offset)
            transfer_res = _graph_request(
                "POST",
                f"{graph_video_base}/{targets.page_id}/videos",
                data={
                    "upload_phase": "transfer",
                    "upload_session_id": upload_session_id,
                    "start_offset": str(start_offset),
                    "access_token": targets.page_token,
                },
                files={"video_file_chunk": ("chunk.mp4", chunk, "video/mp4")},
                timeout=300,
            )
            start_offset = int(transfer_res["start_offset"])
            end_offset = int(transfer_res["end_offset"])

    finish_data: dict[str, Any] = {
        "upload_phase": "finish",
        "upload_session_id": upload_session_id,
        "title": metadata.facebook_title[:255],
        "description": metadata.facebook_caption,
        "access_token": targets.page_token,
    }
    now_utc = datetime.now(timezone.utc)
    if (
        allow_native_schedule
        and scheduled_at_utc
        and now_utc + timedelta(minutes=11) <= scheduled_at_utc <= now_utc + timedelta(days=75)
    ):
        finish_data["published"] = "false"
        finish_data["scheduled_publish_time"] = str(int(scheduled_at_utc.timestamp()))
    else:
        finish_data["published"] = "true"

    if place_id:
        finish_data["place"] = place_id

    finish_res = _graph_request(
        "POST",
        f"{graph_video_base}/{targets.page_id}/videos",
        data=finish_data,
        timeout=120,
    )
    return {
        "mode": "video",
        "video_id": video_id,
        "published": finish_data["published"],
        "url": f"https://www.facebook.com/{targets.page_id}/videos/{video_id}",
        "raw": finish_res,
    }


def publish_to_facebook(
    targets: MetaTargets,
    video_path: Path,
    video_info: VideoInfo,
    metadata: FinalSocialMetadata,
    config: AppConfig,
    place_id: str | None = None,
    scheduled_at_utc: datetime | None = None,
) -> dict[str, Any]:
    if video_info.is_fb_reel_eligible(config.facebook.reels_max_seconds):
        return publish_facebook_reel(
            targets=targets,
            video_path=video_path,
            metadata=metadata,
            place_id=place_id,
            scheduled_at_utc=scheduled_at_utc,
            allow_native_schedule=config.facebook.native_schedule_reels,
        )
    return publish_facebook_video(
        targets=targets,
        video_path=video_path,
        metadata=metadata,
        place_id=place_id,
        scheduled_at_utc=scheduled_at_utc,
        allow_native_schedule=config.facebook.native_schedule_videos,
    )


def publish_to_instagram_reel(
    targets: MetaTargets,
    video_path: Path,
    metadata: FinalSocialMetadata,
    config: AppConfig,
    place_id: str | None = None,
) -> dict[str, Any]:
    if not targets.ig_user_id:
        raise MetaAPIError(
            "Instagram Business/Creator Account ID could not be resolved. "
            "Ensure @tradefrom123 is linked to your Facebook Page and META_IG_USER_ID is accessible."
        )

    graph_base = f"https://graph.facebook.com/{targets.graph_version}"
    create_payload: dict[str, Any] = {
        "media_type": "REELS",
        "upload_type": "resumable",
        "caption": metadata.instagram_caption[:2200],
        "share_to_feed": "true" if config.instagram.share_to_feed else "false",
        "access_token": targets.ig_token,
    }
    if place_id:
        create_payload["location_id"] = place_id

    container_res = _graph_request(
        "POST",
        f"{graph_base}/{targets.ig_user_id}/media",
        data=create_payload,
        timeout=60,
    )
    container_id = str(container_res["id"])

    upload_url = f"https://rupload.facebook.com/ig-api-upload/{targets.graph_version}/{container_id}"
    file_size = video_path.stat().st_size
    with video_path.open("rb") as fh:
        _graph_request(
            "POST",
            upload_url,
            headers={
                "Authorization": f"OAuth {targets.ig_token}",
                "offset": "0",
                "file_size": str(file_size),
            },
            data=fh,
            timeout=600,
        )

    # Poll until Instagram finishes processing container
    deadline = time.monotonic() + 600.0
    while True:
        status_res = _graph_request(
            "GET",
            f"{graph_base}/{container_id}",
            params={
                "fields": "status_code,status",
                "access_token": targets.ig_token,
            },
            timeout=30,
        )
        code = str(status_res.get("status_code") or "").upper()
        if code == "FINISHED":
            break
        if code in {"ERROR", "EXPIRED"}:
            raise MetaAPIError(f"Instagram container failed ({code}): {status_res}")
        if time.monotonic() > deadline:
            raise TimeoutError(f"Timed out waiting for Instagram container {container_id}: {status_res}")
        time.sleep(10)

    pub_res = _graph_request(
        "POST",
        f"{graph_base}/{targets.ig_user_id}/media_publish",
        data={
            "creation_id": container_id,
            "access_token": targets.ig_token,
        },
        timeout=60,
    )
    media_id = str(pub_res["id"])

    permalink = ""
    try:
        link_res = _graph_request(
            "GET",
            f"{graph_base}/{media_id}",
            params={"fields": "permalink", "access_token": targets.ig_token},
            timeout=20,
        )
        permalink = str(link_res.get("permalink", ""))
    except MetaAPIError:
        pass

    return {
        "container_id": container_id,
        "media_id": media_id,
        "url": permalink or f"https://www.instagram.com/tradefrom123/",
    }
