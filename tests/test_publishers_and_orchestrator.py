from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from publisher.ai_metadata import FinalSocialMetadata
from publisher.config import AppConfig, SecretsConfig
from publisher.drive_client import DriveFileItem, DriveFolders
from publisher.main import is_due_for_direct_publish, process_single_video
from publisher.media_processor import VideoInfo
from publisher.meta_publisher import MetaTargets, publish_to_instagram_reel, resolve_meta_place_id
from publisher.youtube_publisher import upload_to_youtube


def _metadata() -> FinalSocialMetadata:
    return FinalSocialMetadata(
        youtube_title="Test Trading Video #Shorts",
        youtube_description="Summary\n\nDisclaimer",
        youtube_tags=["trading", "india"],
        instagram_caption="Hook\n\nDisclaimer\n\n#TradeFrom123",
        facebook_title="Test Trading Video",
        facebook_caption="FB Caption\n\nDisclaimer",
        hashtags=["#TradeFrom123"],
        location_name="Mumbai, India",
    )


def test_is_due_for_direct_publish_with_grace():
    now = datetime(2026, 12, 31, 14, 0, tzinfo=timezone.utc)
    assert is_due_for_direct_publish(None, now, grace_minutes=5)
    assert is_due_for_direct_publish(now + timedelta(minutes=4), now, grace_minutes=5)
    assert not is_due_for_direct_publish(now + timedelta(minutes=15), now, grace_minutes=5)


def test_upload_to_youtube_sets_publish_at_and_location(tmp_path: Path):
    vid = tmp_path / "clip.mp4"
    vid.write_bytes(b"mp4bytes")
    info = VideoInfo(vid, 40.0, 1080, 1920, "h264", "aac", 8, gps_coords=(19.076, 72.8777))
    future = datetime.now(timezone.utc) + timedelta(hours=3)

    captured = {}

    class FakeInsert:
        def next_chunk(self):
            return None, {"id": "yt_abc123"}

    class FakeVideos:
        def insert(self, part, body, media_body):
            captured["part"] = part
            captured["body"] = body
            return FakeInsert()

    class FakeYT:
        def videos(self):
            return FakeVideos()

    with (
        patch("publisher.youtube_publisher.build", return_value=FakeYT()),
        patch("publisher.youtube_publisher.MediaFileUpload", return_value=MagicMock()),
    ):
        res = upload_to_youtube(
            creds=MagicMock(),
            video_path=vid,
            video_info=info,
            metadata=_metadata(),
            config=AppConfig(),
            scheduled_at_utc=future,
        )

    assert res["video_id"] == "yt_abc123"
    assert captured["body"]["status"]["privacyStatus"] == "private"
    assert "publishAt" in captured["body"]["status"]
    assert captured["body"]["recordingDetails"]["locationDescription"] == "Mumbai, India"
    assert captured["body"]["recordingDetails"]["location"]["latitude"] == 19.076


def test_resolve_meta_place_id_handles_missing_permission_gracefully():
    targets = MetaTargets("v26.0", "page1", "ptok", "ig1", "igtok", "ltok")
    mock_resp = MagicMock(ok=False, status_code=403)
    mock_resp.json.return_value = {"error": {"code": 10, "message": "Permission missing"}}
    with patch("publisher.meta_publisher.requests.request", return_value=mock_resp):
        assert resolve_meta_place_id("Mumbai", targets) is None


def test_instagram_reel_resumable_flow(tmp_path: Path):
    vid = tmp_path / "reel.mp4"
    vid.write_bytes(b"mp4data")
    targets = MetaTargets("v26.0", "page1", "ptok", "ig1", "igtok", "ltok")

    responses = [
        MagicMock(ok=True, status_code=200, json=lambda: {"id": "cont_99"}),
        MagicMock(ok=True, status_code=200, json=lambda: {"success": True}),
        MagicMock(ok=True, status_code=200, json=lambda: {"status_code": "FINISHED"}),
        MagicMock(ok=True, status_code=200, json=lambda: {"id": "media_77"}),
        MagicMock(ok=True, status_code=200, json=lambda: {"permalink": "https://www.instagram.com/reel/xyz/"}),
    ]

    with patch("publisher.meta_publisher.requests.request", side_effect=responses) as mock_req:
        res = publish_to_instagram_reel(targets, vid, _metadata(), AppConfig(), place_id="place_1")

    assert res["media_id"] == "media_77"
    assert res["url"] == "https://www.instagram.com/reel/xyz/"
    assert mock_req.call_args_list[0].kwargs["data"]["location_id"] == "place_1"


def test_process_single_video_schedules_yt_now_and_defers_ig_and_fb_reel(tmp_path: Path):
    cfg = AppConfig()
    secrets = SecretsConfig(
        google_client_id="cid",
        google_client_secret="csec",
        google_refresh_token="rtok",
        meta_access_token="mtok",
    )
    folders = DriveFolders("root", "to_post", "posted", "failed", "state")
    future_ist = (datetime.now(timezone.utc) + timedelta(hours=5)).astimezone()
    # Format filename in Asia/Kolkata +5 hours ahead
    from zoneinfo import ZoneInfo

    future_ist = (datetime.now(timezone.utc) + timedelta(hours=5)).astimezone(ZoneInfo("Asia/Kolkata"))
    fname = f"{future_ist.strftime('%Y-%m-%d_%H-%M')}__Test_Setup.mp4"
    item = DriveFileItem(id="file_1", name=fname, mime_type="video/mp4", size=100, parents=["to_post"])

    drive = MagicMock()
    drive.read_json_state.return_value = None
    drive.download_file.side_effect = lambda fid, dest: dest.write_bytes(b"raw")

    ready_path = tmp_path / "ready.mp4"
    ready_path.write_bytes(b"ready")
    info = VideoInfo(ready_path, 45.0, 1080, 1920, "h264", "aac", 100)

    with (
        patch("publisher.main.prepare_publish_video", return_value=(ready_path, info)),
        patch("publisher.main.create_gemini_preview", return_value=ready_path),
        patch("publisher.main.generate_metadata", return_value=_metadata()),
        patch("publisher.main.upload_to_youtube", return_value={"video_id": "yt1"}) as mock_yt,
        patch("publisher.main.publish_to_facebook") as mock_fb,
        patch("publisher.main.publish_to_instagram_reel") as mock_ig,
    ):
        state = process_single_video(
            drive=drive,
            folders=folders,
            video_item=item,
            sidecar_item=None,
            sheet_rows={},
            config=cfg,
            secrets=secrets,
        )

    mock_yt.assert_called_once()
    mock_fb.assert_not_called()
    mock_ig.assert_not_called()
    assert state["platforms"]["youtube"]["status"] == "done"
    drive.move_file.assert_not_called()
