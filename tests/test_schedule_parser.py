from datetime import datetime, timezone

import pytest

from publisher.schedule_parser import (
    build_job_spec,
    parse_datetime_string,
    parse_filename_schedule,
    parse_platforms,
)


def test_parse_filename_schedule_ist_to_utc():
    dt_utc, topic = parse_filename_schedule("2026-12-31_19-30__IPO_Allotment_Trick.mp4", "Asia/Kolkata")
    assert dt_utc == datetime(2026, 12, 31, 14, 0, tzinfo=timezone.utc)
    assert topic == "IPO Allotment Trick"


def test_parse_filename_without_timestamp():
    dt_utc, topic = parse_filename_schedule("Nifty_Breakout_Setup.mov", "Asia/Kolkata")
    assert dt_utc is None
    assert topic == "Nifty Breakout Setup"


def test_parse_datetime_variants():
    assert parse_datetime_string("now", "Asia/Kolkata") is None
    assert parse_datetime_string("", "Asia/Kolkata") is None
    dt = parse_datetime_string("2026-12-31 07:30 PM", "Asia/Kolkata")
    assert dt == datetime(2026, 12, 31, 14, 0, tzinfo=timezone.utc)

    with pytest.raises(ValueError):
        parse_datetime_string("not-a-date", "Asia/Kolkata")


def test_parse_platforms_aliases():
    assert parse_platforms("all") == ("youtube", "facebook", "instagram")
    assert parse_platforms("yt, ig") == ("youtube", "instagram")
    assert parse_platforms(["fb", "youtube"]) == ("facebook", "youtube")


def test_build_job_spec_precedence():
    sidecar = """
    time: 2026-12-31 20:00
    topic: Small Cap Screening
    location: Mumbai, India
    platforms: youtube, instagram
    hashtags: #StockMarket, Nifty50
    """
    spec = build_job_spec(
        drive_file_id="file123",
        filename="2026-12-31_18-00__Old_Name.mp4",
        tz_name="Asia/Kolkata",
        sidecar_text=sidecar,
        sidecar_filename="note.txt",
        cli_overrides={"location": "Bengaluru, India"},
    )
    assert spec.scheduled_at_utc == datetime(2026, 12, 31, 14, 30, tzinfo=timezone.utc)
    assert spec.topic_hint == "Small Cap Screening"
    assert spec.location_override == "Bengaluru, India"
    assert spec.platforms == ("youtube", "instagram")
    assert spec.hashtags_override == ["#StockMarket", "Nifty50"]
