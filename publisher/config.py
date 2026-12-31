"""Configuration and secrets loading for the TradeFrom123 publisher."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class CoordsConfig(BaseModel):
    latitude: float | None = None
    longitude: float | None = None


class YouTubeConfig(BaseModel):
    category_id: str = "27"
    default_language: str = "en"
    default_privacy: str = "public"
    shorts_max_seconds: int = 180
    add_shorts_tag: bool = True


class FacebookConfig(BaseModel):
    reels_max_seconds: int = 90
    native_schedule_reels: bool = False
    native_schedule_videos: bool = True


class InstagramConfig(BaseModel):
    share_to_feed: bool = True
    max_hashtags: int = 15


class AppConfig(BaseModel):
    brand_name: str = "TRADE FROM 123"
    handle: str = "@tradefrom123"
    timezone: str = "Asia/Kolkata"
    default_location: str = "India"
    default_location_coords: CoordsConfig = Field(default_factory=CoordsConfig)
    default_meta_place_id: str = ""

    drive_root_folder: str = "TradeFrom123_AutoPost"
    schedule_sheet_name: str = "TradeFrom123_Schedule"

    gemini_model: str = "gemini-helium"
    gemini_fallback_models: list[str] = Field(
        default_factory=lambda: ["gemini-4-hydrogen", "gemini-3.5-flash-lite"]
    )
    niche_context: str = (
        "Indian stock market trading and investing education, IPOs, swing setups, "
        "and stock screening."
    )
    disclaimer: str = (
        "Disclaimer: Educational and informational purposes only — not financial "
        "or investment advice. Consult a registered financial advisor before investing."
    )
    short_disclaimer: str = (
        "Disclaimer: Educational purposes only — not financial advice."
    )

    youtube: YouTubeConfig = Field(default_factory=YouTubeConfig)
    facebook: FacebookConfig = Field(default_factory=FacebookConfig)
    instagram: InstagramConfig = Field(default_factory=InstagramConfig)

    schedule_grace_minutes: int = 5
    max_retries_per_video: int = 3


@dataclass
class SecretsConfig:
    google_client_id: str = ""
    google_client_secret: str = ""
    google_refresh_token: str = ""
    gemini_api_key: str = ""

    meta_access_token: str = ""
    meta_page_token: str = ""
    meta_page_id: str = ""
    meta_ig_user_id: str = ""
    meta_graph_version: str = "v26.0"
    meta_app_id: str = ""
    meta_app_secret: str = ""

    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> SecretsConfig:
        return cls(
            google_client_id=os.getenv("GOOGLE_CLIENT_ID", "").strip(),
            google_client_secret=os.getenv("GOOGLE_CLIENT_SECRET", "").strip(),
            google_refresh_token=os.getenv("GOOGLE_REFRESH_TOKEN", "").strip(),
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            meta_access_token=os.getenv("META_ACCESS_TOKEN", "").strip(),
            meta_page_token=os.getenv("META_PAGE_TOKEN", "").strip(),
            meta_page_id=os.getenv("META_PAGE_ID", "").strip(),
            meta_ig_user_id=os.getenv("META_IG_USER_ID", "").strip(),
            meta_graph_version=os.getenv("META_GRAPH_VERSION", "v26.0").strip() or "v26.0",
            meta_app_id=os.getenv("META_APP_ID", "").strip(),
            meta_app_secret=os.getenv("META_APP_SECRET", "").strip(),
        )

    def has_google_oauth(self) -> bool:
        return bool(
            self.google_client_id and self.google_client_secret and self.google_refresh_token
        )

    def effective_meta_token(self) -> str:
        return self.meta_page_token or self.meta_access_token


def load_config(config_path: str | Path = "config.yaml") -> AppConfig:
    path = Path(config_path)
    if not path.exists():
        return AppConfig()
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return AppConfig.model_validate(data)
