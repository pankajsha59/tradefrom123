"""CLI entrypoint and orchestration for TradeFrom123 social video publishing."""

from __future__ import annotations

import argparse
import logging
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from publisher.ai_metadata import FinalSocialMetadata, generate_metadata
from publisher.config import AppConfig, SecretsConfig, load_config
from publisher.drive_client import DriveClient, DriveFileItem, DriveFolders, build_google_credentials
from publisher.media_processor import VideoInfo, create_gemini_preview, prepare_publish_video
from publisher.meta_publisher import (
    MetaTargets,
    publish_to_facebook,
    publish_to_instagram_reel,
    resolve_meta_place_id,
    resolve_meta_targets,
)
from publisher.schedule_parser import VideoJobSpec, build_job_spec
from publisher.youtube_publisher import upload_to_youtube

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("tradefrom123.publisher")


def is_due_for_direct_publish(
    scheduled_at_utc: datetime | None,
    now_utc: datetime,
    grace_minutes: int,
) -> bool:
    if scheduled_at_utc is None:
        return True
    return now_utc >= (scheduled_at_utc - timedelta(minutes=grace_minutes))


def can_native_schedule_facebook(
    video_info: VideoInfo,
    scheduled_at_utc: datetime | None,
    now_utc: datetime,
    config: AppConfig,
) -> bool:
    if scheduled_at_utc is None:
        return True
    if video_info.is_fb_reel_eligible(config.facebook.reels_max_seconds):
        if not config.facebook.native_schedule_reels:
            return False
        return (now_utc + timedelta(minutes=11)) <= scheduled_at_utc <= (now_utc + timedelta(days=29))
    if not config.facebook.native_schedule_videos:
        return False
    return (now_utc + timedelta(minutes=11)) <= scheduled_at_utc <= (now_utc + timedelta(days=75))


def find_matching_sidecar(
    video_item: DriveFileItem,
    folder_items: list[DriveFileItem],
) -> DriveFileItem | None:
    stem = Path(video_item.name).stem.lower()
    for ext in (".json", ".txt"):
        target_name = f"{stem}{ext}"
        for item in folder_items:
            if item.id != video_item.id and item.name.lower() == target_name:
                return item
    return None


def process_single_video(
    *,
    drive: DriveClient,
    folders: DriveFolders,
    video_item: DriveFileItem,
    sidecar_item: DriveFileItem | None,
    sheet_rows: dict[str, dict[str, str]],
    config: AppConfig,
    secrets: SecretsConfig,
    cli_overrides: dict[str, str] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    state_filename = f"{video_item.id}.json"
    state: dict[str, Any] = drive.read_json_state(folders.state_id, state_filename) or {
        "drive_file_id": video_item.id,
        "filename": video_item.name,
        "platforms": {},
        "retries": 0,
    }

    sidecar_text = drive.read_text_file(sidecar_item.id) if sidecar_item else None
    sheet_row = sheet_rows.get(video_item.id) or sheet_rows.get(video_item.name)

    spec: VideoJobSpec = build_job_spec(
        drive_file_id=video_item.id,
        filename=video_item.name,
        tz_name=config.timezone,
        sidecar_text=sidecar_text,
        sidecar_filename=sidecar_item.name if sidecar_item else "",
        sheet_row=sheet_row,
        cli_overrides=cli_overrides,
    )

    now_utc = datetime.now(timezone.utc)
    if spec.scheduled_at_utc:
        state["scheduled_at_utc"] = spec.scheduled_at_utc.isoformat()

    pending_platforms = [
        p for p in spec.platforms if state["platforms"].get(p, {}).get("status") != "done"
    ]
    if not pending_platforms:
        logger.info("All requested platforms already done for %s; moving to Posted.", video_item.name)
        if not dry_run:
            drive.move_file(video_item.id, folders.posted_id)
            if sidecar_item:
                drive.move_file(sidecar_item.id, folders.posted_id)
        return state

    # Decide if anything actually needs work on this run before downloading large video
    yt_needed = "youtube" in pending_platforms
    fb_needed = "facebook" in pending_platforms
    ig_needed = "instagram" in pending_platforms
    direct_due = is_due_for_direct_publish(spec.scheduled_at_utc, now_utc, config.schedule_grace_minutes)

    if not yt_needed and not direct_due and "metadata" in state:
        # Check if FB video native schedule is eligible or if we should wait
        fb_is_video = (state.get("video_info") or {}).get("fb_mode") == "video"
        if not (fb_needed and fb_is_video and config.facebook.native_schedule_videos):
            logger.info(
                "Video %s waiting for scheduled_at_utc=%s (now=%s). Skipping download for now.",
                video_item.name,
                spec.scheduled_at_utc,
                now_utc.isoformat(),
            )
            return state

    with tempfile.TemporaryDirectory(prefix="tradefrom123_") as tmpdir_str:
        tmpdir = Path(tmpdir_str)
        raw_path = tmpdir / video_item.name
        logger.info("Downloading %s (%s) from Google Drive...", video_item.name, video_item.id)
        drive.download_file(video_item.id, raw_path)

        ready_path, video_info = prepare_publish_video(raw_path, tmpdir / "processed")
        fb_mode = "reel" if video_info.is_fb_reel_eligible(config.facebook.reels_max_seconds) else "video"
        state["video_info"] = {
            "duration_sec": video_info.duration_sec,
            "width": video_info.width,
            "height": video_info.height,
            "fb_mode": fb_mode,
        }

        if "metadata" in state and not cli_overrides:
            metadata = FinalSocialMetadata.model_validate(state["metadata"])
        else:
            preview_path = create_gemini_preview(ready_path, tmpdir / "preview")
            metadata = generate_metadata(
                video_path=preview_path,
                video_info=video_info,
                config=config,
                spec=spec,
                gemini_api_key=secrets.gemini_api_key,
            )
            state["metadata"] = metadata.model_dump()

        logger.info("Prepared metadata for '%s': YT title='%s'", video_item.name, metadata.youtube_title)
        if dry_run:
            logger.info("[DRY RUN] Generated metadata:\n%s", metadata.model_dump_json(indent=2))
            return state

        drive.write_json_state(folders.state_id, state_filename, state)

        any_error = False

        if yt_needed:
            try:
                yt_res = upload_to_youtube(
                    creds=drive.creds,
                    video_path=ready_path,
                    video_info=video_info,
                    metadata=metadata,
                    config=config,
                    scheduled_at_utc=spec.scheduled_at_utc,
                )
                state["platforms"]["youtube"] = {"status": "done", "result": yt_res}
                logger.info("YouTube done: %s", yt_res)
            except Exception as exc:  # noqa: BLE001
                any_error = True
                state["platforms"]["youtube"] = {"status": "error", "error": str(exc)}
                logger.exception("YouTube upload failed for %s", video_item.name)

        meta_targets: MetaTargets | None = None
        place_id: str | None = None
        need_meta = (fb_needed and (direct_due or can_native_schedule_facebook(video_info, spec.scheduled_at_utc, now_utc, config))) or (
            ig_needed and direct_due
        )

        if need_meta:
            try:
                meta_targets = resolve_meta_targets(secrets)
                place_id = resolve_meta_place_id(
                    location_name=metadata.location_name,
                    targets=meta_targets,
                    explicit_place_id=spec.meta_place_id_override or config.default_meta_place_id,
                )
            except Exception as exc:  # noqa: BLE001
                any_error = True
                logger.exception("Meta target resolution failed for %s", video_item.name)
                if fb_needed:
                    state["platforms"]["facebook"] = {"status": "error", "error": str(exc)}
                if ig_needed:
                    state["platforms"]["instagram"] = {"status": "error", "error": str(exc)}

        if meta_targets and fb_needed:
            if direct_due or can_native_schedule_facebook(video_info, spec.scheduled_at_utc, now_utc, config):
                try:
                    fb_res = publish_to_facebook(
                        targets=meta_targets,
                        video_path=ready_path,
                        video_info=video_info,
                        metadata=metadata,
                        config=config,
                        place_id=place_id,
                        scheduled_at_utc=spec.scheduled_at_utc if not direct_due else None,
                    )
                    state["platforms"]["facebook"] = {"status": "done", "result": fb_res}
                    logger.info("Facebook done: %s", fb_res.get("url"))
                except Exception as exc:  # noqa: BLE001
                    any_error = True
                    state["platforms"]["facebook"] = {"status": "error", "error": str(exc)}
                    logger.exception("Facebook publish failed for %s", video_item.name)

        if meta_targets and ig_needed and direct_due:
            try:
                ig_res = publish_to_instagram_reel(
                    targets=meta_targets,
                    video_path=ready_path,
                    metadata=metadata,
                    config=config,
                    place_id=place_id,
                )
                state["platforms"]["instagram"] = {"status": "done", "result": ig_res}
                logger.info("Instagram done: %s", ig_res.get("url"))
            except Exception as exc:  # noqa: BLE001
                any_error = True
                state["platforms"]["instagram"] = {"status": "error", "error": str(exc)}
                logger.exception("Instagram publish failed for %s", video_item.name)

        if any_error:
            state["retries"] = int(state.get("retries", 0)) + 1

        drive.write_json_state(folders.state_id, state_filename, state)

        all_done = all(
            state["platforms"].get(p, {}).get("status") == "done" for p in spec.platforms
        )
        if all_done:
            logger.info("All platforms complete for %s; moving to Posted.", video_item.name)
            drive.move_file(video_item.id, folders.posted_id)
            if sidecar_item:
                drive.move_file(sidecar_item.id, folders.posted_id)
            drive.write_json_state(folders.posted_id, f"receipt_{video_item.name}.json", state)
        elif int(state.get("retries", 0)) >= config.max_retries_per_video:
            logger.error(
                "Max retries reached for %s; moving to Failed.", video_item.name
            )
            drive.move_file(video_item.id, folders.failed_id)
            if sidecar_item:
                drive.move_file(sidecar_item.id, folders.failed_id)
            drive.write_json_state(folders.failed_id, f"error_{video_item.name}.json", state)

    return state


def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TradeFrom123 social video auto-publisher")
    parser.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    parser.add_argument(
        "--mode",
        choices=("queue", "single", "setup-drive"),
        default="queue",
        help="Run mode",
    )
    parser.add_argument("--drive-file-id", default="", help="Specific Drive file ID or filename")
    parser.add_argument("--scheduled-time", default="", help="Scheduled time override (IST or ISO)")
    parser.add_argument("--topic-hint", default="", help="Topic hint for AI metadata")
    parser.add_argument("--location", default="", help="Location override")
    parser.add_argument("--disclaimer", default="", help="Disclaimer override")
    parser.add_argument("--platforms", default="", help="Comma-separated platforms or 'all'")
    parser.add_argument("--title-override", default="", help="Explicit title override")
    parser.add_argument("--caption-override", default="", help="Explicit caption override")
    parser.add_argument("--dry-run", action="store_true", help="Do not publish or move Drive files")

    args = parser.parse_args(argv)
    config = load_config(args.config)
    secrets = SecretsConfig.from_env()

    creds = build_google_credentials(secrets)
    drive = DriveClient(creds)
    folders = drive.ensure_workspace(config.drive_root_folder)

    if args.mode == "setup-drive":
        logger.info(
            "Drive workspace ready! Folder '%s' -> To_Post=%s, Posted=%s, Failed=%s",
            config.drive_root_folder,
            folders.to_post_id,
            folders.posted_id,
            folders.failed_id,
        )
        return 0

    folder_items = drive.list_folder_files(folders.to_post_id)
    sheet_rows = drive.load_schedule_sheet_rows(folders.root_id, config.schedule_sheet_name)

    cli_overrides = {
        "scheduled_time": args.scheduled_time,
        "topic_hint": args.topic_hint,
        "location": args.location,
        "disclaimer": args.disclaimer,
        "platforms": args.platforms,
        "title_override": args.title_override,
        "caption_override": args.caption_override,
    }

    if args.mode == "single":
        if not args.drive_file_id:
            raise ValueError("--drive-file-id is required when --mode=single")
        # Support either Drive file ID or filename in To_Post
        match_by_name = next(
            (i for i in folder_items if i.name.lower() == args.drive_file_id.strip().lower()),
            None,
        )
        video_item = match_by_name or drive.get_file_meta(args.drive_file_id.strip())
        sidecar_item = find_matching_sidecar(video_item, folder_items)
        process_single_video(
            drive=drive,
            folders=folders,
            video_item=video_item,
            sidecar_item=sidecar_item,
            sheet_rows=sheet_rows,
            config=config,
            secrets=secrets,
            cli_overrides=cli_overrides,
            dry_run=args.dry_run,
        )
        return 0

    video_items = [item for item in folder_items if drive.is_video_file(item)]
    if not video_items:
        logger.info("No videos found in Google Drive folder '%s/To_Post'.", config.drive_root_folder)
        return 0

    for video_item in video_items:
        sidecar_item = find_matching_sidecar(video_item, folder_items)
        process_single_video(
            drive=drive,
            folders=folders,
            video_item=video_item,
            sidecar_item=sidecar_item,
            sheet_rows=sheet_rows,
            config=config,
            secrets=secrets,
            cli_overrides=cli_overrides,
            dry_run=args.dry_run,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli())
