"""AI metadata generation using Google Gemini Interactions API with safe formatting."""

from __future__ import annotations

import logging
import time
from pathlib import Path

from google import genai
from pydantic import BaseModel, Field

from publisher.config import AppConfig
from publisher.media_processor import VideoInfo
from publisher.schedule_parser import VideoJobSpec

logger = logging.getLogger(__name__)


class RawAIMetadata(BaseModel):
    youtube_title: str = Field(description="Punchy SEO YouTube title under 90 characters.")
    youtube_summary: str = Field(
        description="2-4 clear sentences summarizing key takeaways for YouTube viewers."
    )
    youtube_tags: list[str] = Field(
        description="8 to 15 relevant search keywords without # prefix."
    )
    instagram_hook_caption: str = Field(
        description="Engaging short caption (2-4 lines) tailored for Instagram Reels."
    )
    facebook_caption: str = Field(
        description="Engaging 2-4 sentence caption tailored for Facebook viewers."
    )
    hashtags: list[str] = Field(
        description="8 to 12 concise relevant hashtags (with or without leading #)."
    )
    location_name: str = Field(
        description="Location mentioned or visible in video, or fallback default location."
    )


class FinalSocialMetadata(BaseModel):
    youtube_title: str
    youtube_description: str
    youtube_tags: list[str]
    instagram_caption: str
    facebook_title: str
    facebook_caption: str
    hashtags: list[str]
    location_name: str


def normalize_hashtags(tags: list[str], max_count: int = 15) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        token = "".join(ch for ch in raw.strip() if ch.isalnum() or ch == "_")
        if not token:
            continue
        tag = f"#{token}"
        key = tag.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(tag)
        if len(cleaned) >= max_count:
            break
    return cleaned


def append_if_missing(body: str, addition: str) -> str:
    body_clean = body.strip()
    add_clean = addition.strip()
    if not add_clean:
        return body_clean
    if add_clean.lower() in body_clean.lower():
        return body_clean
    if not body_clean:
        return add_clean
    return f"{body_clean}\n\n{add_clean}"


def build_final_metadata(
    raw: RawAIMetadata,
    config: AppConfig,
    spec: VideoJobSpec,
    video_info: VideoInfo,
) -> FinalSocialMetadata:
    location_name = (spec.location_override or raw.location_name or config.default_location).strip()
    disclaimer_full = (spec.disclaimer_override or config.disclaimer).strip()
    disclaimer_short = (spec.disclaimer_override or config.short_disclaimer).strip()

    base_tags = spec.hashtags_override or raw.hashtags
    hashtags = normalize_hashtags(base_tags, max_count=config.instagram.max_hashtags)
    if not hashtags:
        hashtags = ["#StockMarketIndia", "#TradingEducation", "#TradeFrom123"]
    hashtag_line = " ".join(hashtags)

    is_short = video_info.is_yt_short_eligible(config.youtube.shorts_max_seconds)
    yt_title = (spec.title_override or raw.youtube_title).strip()
    if is_short and config.youtube.add_shorts_tag and "#shorts" not in yt_title.lower():
        suffix = " #Shorts"
        if len(yt_title) + len(suffix) <= 100:
            yt_title = f"{yt_title}{suffix}"
    yt_title = yt_title[:100].strip()

    if spec.description_override:
        yt_desc = spec.description_override
    else:
        yt_desc = raw.youtube_summary.strip()
        if location_name:
            yt_desc = append_if_missing(yt_desc, f"Location: {location_name}")
        yt_desc = append_if_missing(yt_desc, disclaimer_full)
        yt_desc = append_if_missing(yt_desc, hashtag_line)

    if spec.instagram_caption_override:
        ig_caption = spec.instagram_caption_override
    else:
        ig_caption = append_if_missing(raw.instagram_hook_caption, disclaimer_short)
        ig_caption = append_if_missing(ig_caption, hashtag_line)
    ig_caption = ig_caption[:2200]

    if spec.facebook_caption_override:
        fb_caption = spec.facebook_caption_override
    else:
        fb_caption = append_if_missing(raw.facebook_caption, disclaimer_full)
        fb_caption = append_if_missing(fb_caption, hashtag_line)

    fb_title = (spec.title_override or raw.youtube_title).strip()[:255]
    yt_tags = [t.lstrip("#") for t in (raw.youtube_tags or hashtags)][:30]

    return FinalSocialMetadata(
        youtube_title=yt_title,
        youtube_description=yt_desc,
        youtube_tags=yt_tags,
        instagram_caption=ig_caption,
        facebook_title=fb_title,
        facebook_caption=fb_caption,
        hashtags=hashtags,
        location_name=location_name,
    )


def fallback_metadata(config: AppConfig, spec: VideoJobSpec) -> RawAIMetadata:
    topic = spec.topic_hint or "Indian Stock Market Analysis & Trading Setup"
    loc = spec.location_override or config.default_location
    return RawAIMetadata(
        youtube_title=f"{topic[:85]} | {config.handle}",
        youtube_summary=(
            f"{topic}. Watch till the end for key chart levels, stock screening "
            f"insights, and risk management notes from {config.brand_name}."
        ),
        youtube_tags=[
            "stock market india",
            "trading education",
            "nifty",
            "ipo analysis",
            "swing trading",
            "tradefrom123",
        ],
        instagram_hook_caption=(
            f"{topic}\n\nSave this reel and follow {config.handle} for daily market education."
        ),
        facebook_caption=(
            f"{topic}\n\nFollow {config.brand_name} ({config.handle}) for educational "
            "stock market setups and IPO insights."
        ),
        hashtags=[
            "#StockMarketIndia",
            "#TradingEducation",
            "#Nifty50",
            "#IPOIndia",
            "#SwingTrading",
            "#TradeFrom123",
        ],
        location_name=loc,
    )


def generate_metadata(
    video_path: Path,
    video_info: VideoInfo,
    config: AppConfig,
    spec: VideoJobSpec,
    gemini_api_key: str,
) -> FinalSocialMetadata:
    # If all required fields were overridden explicitly, skip Gemini call
    if (
        spec.title_override
        and spec.description_override
        and spec.instagram_caption_override
        and spec.facebook_caption_override
    ):
        return build_final_metadata(fallback_metadata(config, spec), config, spec, video_info)

    if not gemini_api_key:
        logger.warning("GEMINI_API_KEY not set; using deterministic template metadata.")
        return build_final_metadata(fallback_metadata(config, spec), config, spec, video_info)

    client = genai.Client(api_key=gemini_api_key)
    models_to_try = [config.gemini_model, *config.gemini_fallback_models]

    prompt = (
        f"You are writing social media metadata for {config.brand_name} ({config.handle}).\n"
        f"Channel niche: {config.niche_context}\n"
        f"Video duration: {video_info.duration_sec:.1f} seconds.\n"
        f"Topic hint from filename/notes: '{spec.topic_hint or 'none'}'.\n"
        f"Default location if none is explicitly shown/mentioned: '{spec.location_override or config.default_location}'.\n\n"
        "Watch and listen carefully to the video and generate accurate, engaging metadata.\n"
        "Rules:\n"
        "1. Do NOT invent fake prices, returns, or guaranteed profit claims.\n"
        "2. Do NOT add any disclaimer text yourself — the pipeline appends the official disclaimer automatically.\n"
        "3. Keep youtube_title under 85 characters, punchy, clear, and accurate to what is actually in the video.\n"
        "4. Write instagram_hook_caption and facebook_caption concisely without hashtags at the end (hashtags go in the hashtags array).\n"
    )

    uploaded = None
    try:
        logger.info("Uploading %s to Gemini Files API...", video_path.name)
        uploaded = client.files.upload(file=str(video_path))
        deadline = time.monotonic() + 300.0
        while not uploaded.state or uploaded.state.name != "ACTIVE":
            if uploaded.state and uploaded.state.name == "FAILED":
                raise RuntimeError(f"Gemini file processing failed for {video_path.name}")
            if time.monotonic() > deadline:
                raise TimeoutError("Timed out waiting for Gemini file processing")
            time.sleep(5)
            uploaded = client.files.get(name=uploaded.name)

        last_err: Exception | None = None
        for model_name in models_to_try:
            try:
                logger.info("Generating metadata with model=%s ...", model_name)
                interaction = client.interactions.create(
                    model=model_name,
                    input=[
                        {
                            "type": "video",
                            "uri": uploaded.uri,
                            "mime_type": uploaded.mime_type or "video/mp4",
                        },
                        {"type": "text", "text": prompt},
                    ],
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": RawAIMetadata.model_json_schema(),
                    },
                    store=False,
                )
                if not interaction.output_text:
                    raise ValueError(f"Empty output_text from {model_name}")
                raw_meta = RawAIMetadata.model_validate_json(interaction.output_text)
                return build_final_metadata(raw_meta, config, spec, video_info)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Model %s failed: %s", model_name, exc)
                last_err = exc

        logger.error("All Gemini models failed (%s); falling back to template metadata.", last_err)
        return build_final_metadata(fallback_metadata(config, spec), config, spec, video_info)
    finally:
        if uploaded and getattr(uploaded, "name", None):
            try:
                client.files.delete(name=uploaded.name)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Ignoring Gemini file cleanup error: %s", exc)
