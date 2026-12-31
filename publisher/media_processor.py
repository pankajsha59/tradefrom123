"""Video inspection and FFmpeg normalization for YouTube, Facebook, and Instagram."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class VideoInfo:
    path: Path
    duration_sec: float
    width: int
    height: int
    video_codec: str
    audio_codec: str | None
    size_bytes: int
    gps_coords: tuple[float, float] | None = None

    @property
    def is_vertical_or_square(self) -> bool:
        return self.height >= self.width

    def is_fb_reel_eligible(self, reels_max_seconds: int = 90) -> bool:
        return self.is_vertical_or_square and 3.0 <= self.duration_sec <= float(reels_max_seconds)

    def is_yt_short_eligible(self, shorts_max_seconds: int = 180) -> bool:
        return self.is_vertical_or_square and 1.0 <= self.duration_sec <= float(shorts_max_seconds)


def parse_iso6709_location(raw: str | None) -> tuple[float, float] | None:
    """Parse ISO 6709 strings like '+19.0760+072.8777+014.000/' into (lat, lng)."""
    if not raw:
        return None
    m = re.match(r"^\s*([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)", raw.strip())
    if not m:
        return None
    lat, lng = float(m.group(1)), float(m.group(2))
    if -90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0:
        return (lat, lng)
    return None


def probe_video(video_path: Path) -> VideoInfo:
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    proc = subprocess.run(cmd, check=True, capture_output=True, text=True)
    data = json.loads(proc.stdout)

    fmt = data.get("format", {})
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not v_stream:
        raise ValueError(f"No video stream found in {video_path}")
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration = float(fmt.get("duration") or v_stream.get("duration") or 0.0)
    width = int(v_stream.get("width") or 0)
    height = int(v_stream.get("height") or 0)

    # Apply rotation metadata if video was recorded vertically with rotate tag
    rotation = 0
    for sd in v_stream.get("side_data_list", []):
        if "rotation" in sd:
            rotation = abs(int(float(sd["rotation"])))
    if not rotation and v_stream.get("tags", {}).get("rotate"):
        rotation = abs(int(float(v_stream["tags"]["rotate"])))
    if rotation in {90, 270}:
        width, height = height, width

    tags = fmt.get("tags", {}) or {}
    gps = (
        parse_iso6709_location(tags.get("location"))
        or parse_iso6709_location(tags.get("location-eng"))
        or parse_iso6709_location(tags.get("com.apple.quicktime.location.ISO6709"))
    )

    return VideoInfo(
        path=video_path,
        duration_sec=duration,
        width=width,
        height=height,
        video_codec=str(v_stream.get("codec_name") or ""),
        audio_codec=str(a_stream.get("codec_name")) if a_stream else None,
        size_bytes=video_path.stat().st_size,
        gps_coords=gps,
    )


def prepare_publish_video(input_path: Path, output_dir: Path) -> tuple[Path, VideoInfo]:
    """Transcode raw video into H.264/AAC MP4 compatible with YT, FB, and IG."""
    output_dir.mkdir(parents=True, exist_ok=True)
    info = probe_video(input_path)
    out_path = output_dir / f"{input_path.stem}_ready.mp4"

    # Fast-path remux if already H.264 + AAC MP4 with even dimensions and <= 280 MB
    is_clean_mp4 = (
        input_path.suffix.lower() == ".mp4"
        and info.video_codec == "h264"
        and info.audio_codec == "aac"
        and info.width % 2 == 0
        and info.height % 2 == 0
        and info.size_bytes <= 280 * 1024 * 1024
    )
    if is_clean_mp4:
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(input_path),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(out_path),
        ]
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        return out_path, probe_video(out_path)

    # Full normalize to H.264 yuv420p + AAC stereo (adding silent audio if missing)
    vf_filters = ["scale=trunc(iw/2)*2:trunc(ih/2)*2"]
    if info.width > 1920 or info.height > 1920:
        vf_filters.insert(
            0,
            "scale='min(1920,iw)':'min(1920,ih)':force_original_aspect_ratio=decrease",
        )

    cmd = ["ffmpeg", "-y", "-i", str(input_path)]
    if info.audio_codec is None:
        cmd.extend(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"])

    cmd.extend(
        [
            "-vf",
            ",".join(vf_filters),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-profile:v",
            "high",
            "-level",
            "4.1",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
        ]
    )
    if info.audio_codec is None:
        cmd.append("-shortest")
    cmd.append(str(out_path))

    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return out_path, probe_video(out_path)


def create_gemini_preview(video_path: Path, output_dir: Path, max_bytes: int = 75 * 1024 * 1024) -> Path:
    """Create a smaller <=720p preview if the file exceeds max_bytes for fast Gemini upload."""
    if video_path.stat().st_size <= max_bytes:
        return video_path

    preview_path = output_dir / f"{video_path.stem}_gemini_preview.mp4"
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(video_path),
        "-vf",
        "scale='min(720,iw)':'min(720,ih)':force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "30",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-ac",
        "1",
        "-movflags",
        "+faststart",
        str(preview_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return preview_path
