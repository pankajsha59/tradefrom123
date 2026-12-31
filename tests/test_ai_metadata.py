from pathlib import Path

from publisher.ai_metadata import (
    RawAIMetadata,
    append_if_missing,
    build_final_metadata,
    generate_metadata,
    normalize_hashtags,
)
from publisher.config import AppConfig
from publisher.media_processor import VideoInfo
from publisher.schedule_parser import VideoJobSpec


def _sample_video_info(height: int = 1920, width: int = 1080, duration: float = 45.0) -> VideoInfo:
    return VideoInfo(
        path=Path("sample.mp4"),
        duration_sec=duration,
        width=width,
        height=height,
        video_codec="h264",
        audio_codec="aac",
        size_bytes=5_000_000,
    )


def test_normalize_hashtags_deduplicates_and_caps():
    tags = normalize_hashtags(["StockMarket", "#stockmarket", "IPO_2026", "!!", "Nifty"], max_count=3)
    assert tags == ["#StockMarket", "#IPO_2026", "#Nifty"]


def test_append_if_missing_avoids_duplicate():
    text = "Watch this setup.\n\nDisclaimer: Educational only."
    assert append_if_missing(text, "Disclaimer: Educational only.") == text


def test_build_final_metadata_adds_shorts_tag_and_disclaimer():
    cfg = AppConfig()
    spec = VideoJobSpec(drive_file_id="1", filename="ipo.mp4", topic_hint="IPO Strategy")
    raw = RawAIMetadata(
        youtube_title="How to Pick Strong IPOs",
        youtube_summary="Key allotment tips for retail investors.",
        youtube_tags=["ipo", "stock market"],
        instagram_hook_caption="Don't apply for IPOs without checking this!",
        facebook_caption="Here is how to evaluate upcoming IPOs.",
        hashtags=["IPOIndia", "#StockMarketIndia"],
        location_name="",
    )
    meta = build_final_metadata(raw, cfg, spec, _sample_video_info(1920, 1080, 50.0))

    assert meta.youtube_title.endswith("#Shorts")
    assert len(meta.youtube_title) <= 100
    assert "Location: India" in meta.youtube_description
    assert cfg.disclaimer in meta.youtube_description
    assert cfg.short_disclaimer in meta.instagram_caption
    assert len(meta.instagram_caption) <= 2200
    assert cfg.disclaimer in meta.facebook_caption


def test_generate_metadata_falls_back_without_gemini_key():
    cfg = AppConfig()
    spec = VideoJobSpec(drive_file_id="1", filename="nifty.mp4", topic_hint="Nifty Levels")
    meta = generate_metadata(Path("dummy.mp4"), _sample_video_info(), cfg, spec, gemini_api_key="")
    assert "Nifty Levels" in meta.youtube_title
    assert cfg.disclaimer in meta.youtube_description
