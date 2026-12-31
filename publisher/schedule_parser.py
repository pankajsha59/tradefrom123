"""Parsing scheduled times, platform targets, and sidecar hints for Drive videos."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ALL_PLATFORMS = ("youtube", "facebook", "instagram")

FILENAME_DT_PATTERNS = [
    # 2026-12-31_19-30__topic.mp4 or 2026-12-31_19-30_topic.mp4 or 2026-12-31T19:30_topic.mp4
    re.compile(
        r"^(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})[T _-](?P<H>\d{2})[:-](?P<M>\d{2})"
        r"(?:[ _-]{1,2}(?P<rest>.*))?$"
    ),
    # 2026-12-31_1930__topic.mp4
    re.compile(
        r"^(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})[T _-](?P<H>\d{2})(?P<M>\d{2})"
        r"(?:[ _-]{1,2}(?P<rest>.*))?$"
    ),
]


@dataclass
class VideoJobSpec:
    drive_file_id: str
    filename: str
    scheduled_at_utc: datetime | None = None
    topic_hint: str = ""
    location_override: str = ""
    disclaimer_override: str = ""
    platforms: tuple[str, ...] = ALL_PLATFORMS
    title_override: str = ""
    description_override: str = ""
    instagram_caption_override: str = ""
    facebook_caption_override: str = ""
    hashtags_override: list[str] = field(default_factory=list)
    meta_place_id_override: str = ""


def parse_platforms(raw: str | list[str] | None) -> tuple[str, ...]:
    if not raw:
        return ALL_PLATFORMS
    if isinstance(raw, list):
        tokens = [str(x).strip().lower() for x in raw if str(x).strip()]
    else:
        tokens = [t.strip().lower() for t in str(raw).replace(";", ",").split(",") if t.strip()]

    if not tokens or "all" in tokens:
        return ALL_PLATFORMS

    aliases = {
        "yt": "youtube",
        "youtube": "youtube",
        "fb": "facebook",
        "facebook": "facebook",
        "ig": "instagram",
        "insta": "instagram",
        "instagram": "instagram",
    }
    resolved: list[str] = []
    for token in tokens:
        mapped = aliases.get(token)
        if mapped and mapped not in resolved:
            resolved.append(mapped)
    return tuple(resolved) if resolved else ALL_PLATFORMS


def parse_datetime_string(raw: str | None, tz_name: str = "Asia/Kolkata") -> datetime | None:
    if raw is None:
        return None
    text = raw.strip()
    if not text or text.lower() in {"now", "immediate", "immediately", "asap"}:
        return None

    tz = ZoneInfo(tz_name)
    # Normalize common underscore separator: 2026-12-31_19-30 or 2026-12-31_19:30
    normalized = text
    m = re.match(
        r"^(\d{4}-\d{2}-\d{2})[_T ](\d{2})[:-](\d{2})(?:[:-](\d{2}))?$",
        normalized,
    )
    if m:
        y_m_d, hh, mm, ss = m.group(1), m.group(2), m.group(3), m.group(4) or "00"
        dt = datetime.fromisoformat(f"{y_m_d}T{hh}:{mm}:{ss}")
        return dt.replace(tzinfo=tz).astimezone(timezone.utc)

    # ISO-8601 (with Z or explicit offset or naive)
    try:
        iso_text = normalized[:-1] + "+00:00" if normalized.endswith("Z") else normalized
        dt = datetime.fromisoformat(iso_text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass

    formats = [
        "%Y-%m-%d %I:%M %p",
        "%Y-%m-%d %I:%M%p",
        "%d-%m-%Y %H:%M",
        "%d-%m-%Y %I:%M %p",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y %I:%M %p",
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(normalized, fmt).replace(tzinfo=tz)
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue

    raise ValueError(
        f"Could not parse scheduled time '{raw}'. "
        "Use formats like '2026-12-31 19:30', '2026-12-31 07:30 PM', or 'now'."
    )


def parse_filename_schedule(
    filename: str, tz_name: str = "Asia/Kolkata"
) -> tuple[datetime | None, str]:
    stem = Path(filename).stem.strip()
    tz = ZoneInfo(tz_name)
    for pattern in FILENAME_DT_PATTERNS:
        m = pattern.match(stem)
        if m:
            y, mo, d = int(m.group("y")), int(m.group("m")), int(m.group("d"))
            hh, mm = int(m.group("H")), int(m.group("M"))
            dt = datetime(y, mo, d, hh, mm, tzinfo=tz).astimezone(timezone.utc)
            rest = (m.group("rest") or "").lstrip("_- ").strip()
            topic = re.sub(r"[_-]+", " ", rest).strip()
            return dt, topic

    cleaned = re.sub(r"[_-]+", " ", stem).strip()
    return None, cleaned


def parse_sidecar_content(
    content: str, filename: str, tz_name: str = "Asia/Kolkata"
) -> dict[str, object]:
    stripped = content.strip()
    if not stripped:
        return {}

    if filename.lower().endswith(".json") or stripped.startswith("{"):
        data = json.loads(stripped)
        if not isinstance(data, dict):
            return {}
        return data

    result: dict[str, object] = {}
    for line in stripped.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        k = key.strip().lower().replace(" ", "_")
        v = val.strip()
        if k in {"hashtags", "tags"}:
            result[k] = [t.strip() for t in re.split(r"[, ]+", v) if t.strip()]
        else:
            result[k] = v
    return result


def build_job_spec(
    *,
    drive_file_id: str,
    filename: str,
    tz_name: str = "Asia/Kolkata",
    sidecar_text: str | None = None,
    sidecar_filename: str = "",
    sheet_row: dict[str, str] | None = None,
    cli_overrides: dict[str, str] | None = None,
) -> VideoJobSpec:
    scheduled_at_utc, topic_hint = parse_filename_schedule(filename, tz_name=tz_name)
    spec = VideoJobSpec(
        drive_file_id=drive_file_id,
        filename=filename,
        scheduled_at_utc=scheduled_at_utc,
        topic_hint=topic_hint,
    )

    sources: list[dict[str, object]] = []
    if sidecar_text:
        sources.append(parse_sidecar_content(sidecar_text, sidecar_filename, tz_name=tz_name))
    if sheet_row:
        sources.append(dict(sheet_row))
    if cli_overrides:
        sources.append({k: v for k, v in cli_overrides.items() if v is not None and v != ""})

    for src in sources:
        raw_time = (
            src.get("scheduled_time")
            or src.get("scheduled_time_ist")
            or src.get("time")
            or src.get("publish_at")
        )
        if raw_time is not None and str(raw_time).strip() != "":
            if str(raw_time).strip().lower() in {"now", "immediate", "immediately", "asap"}:
                spec.scheduled_at_utc = None
            else:
                spec.scheduled_at_utc = parse_datetime_string(str(raw_time), tz_name=tz_name)

        if src.get("topic") or src.get("topic_hint"):
            spec.topic_hint = str(src.get("topic") or src.get("topic_hint")).strip()
        if src.get("location") or src.get("location_override"):
            spec.location_override = str(
                src.get("location") or src.get("location_override")
            ).strip()
        if src.get("disclaimer") or src.get("disclaimer_override"):
            spec.disclaimer_override = str(
                src.get("disclaimer") or src.get("disclaimer_override")
            ).strip()
        if src.get("platforms"):
            spec.platforms = parse_platforms(src.get("platforms"))  # type: ignore[arg-type]
        if src.get("title") or src.get("title_override"):
            spec.title_override = str(src.get("title") or src.get("title_override")).strip()
        if src.get("description") or src.get("description_override"):
            spec.description_override = str(
                src.get("description") or src.get("description_override")
            ).strip()
        if src.get("instagram_caption") or src.get("caption_override"):
            spec.instagram_caption_override = str(
                src.get("instagram_caption") or src.get("caption_override")
            ).strip()
        if src.get("facebook_caption") or src.get("caption_override"):
            spec.facebook_caption_override = str(
                src.get("facebook_caption") or src.get("caption_override")
            ).strip()
        if src.get("hashtags"):
            tags = src.get("hashtags")
            if isinstance(tags, str):
                spec.hashtags_override = [
                    t.strip() for t in re.split(r"[, ]+", tags) if t.strip()
                ]
            elif isinstance(tags, list):
                spec.hashtags_override = [str(t).strip() for t in tags if str(t).strip()]
        if src.get("meta_place_id"):
            spec.meta_place_id_override = str(src.get("meta_place_id")).strip()

    return spec
