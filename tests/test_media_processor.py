from pathlib import Path
from unittest.mock import patch

from publisher.media_processor import VideoInfo, parse_iso6709_location, prepare_publish_video


def test_parse_iso6709_location():
    assert parse_iso6709_location("+19.0760+072.8777+014.000/") == (19.0760, 72.8777)
    assert parse_iso6709_location("-33.8688+151.2093/") == (-33.8688, 151.2093)
    assert parse_iso6709_location("invalid") is None


def test_video_info_eligibility():
    reel = VideoInfo(Path("a.mp4"), 45.0, 1080, 1920, "h264", "aac", 1024)
    assert reel.is_vertical_or_square
    assert reel.is_fb_reel_eligible(90)
    assert reel.is_yt_short_eligible(180)

    long_horiz = VideoInfo(Path("b.mp4"), 240.0, 1920, 1080, "h264", "aac", 1024)
    assert not long_horiz.is_vertical_or_square
    assert not long_horiz.is_fb_reel_eligible(90)
    assert not long_horiz.is_yt_short_eligible(180)


def test_prepare_publish_video_adds_silent_audio_when_missing(tmp_path: Path):
    raw = tmp_path / "mute_screen.mov"
    raw.write_bytes(b"fake")

    mute_info = VideoInfo(raw, 20.0, 1081, 1921, "hevc", None, 1024)
    clean_info = VideoInfo(tmp_path / "out.mp4", 20.0, 1080, 1920, "h264", "aac", 1024)

    calls = []

    def fake_run(cmd, check, capture_output, text):
        calls.append(cmd)
        return None

    with (
        patch("publisher.media_processor.probe_video", side_effect=[mute_info, clean_info]),
        patch("publisher.media_processor.subprocess.run", side_effect=fake_run),
    ):
        out_path, info = prepare_publish_video(raw, tmp_path / "processed")

    assert out_path.name == "mute_screen_ready.mp4"
    assert info.audio_codec == "aac"
    assert "anullsrc=channel_layout=stereo:sample_rate=44100" in calls[0]
    assert "-shortest" in calls[0]
