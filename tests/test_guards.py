from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from autopilot import guards

CH = {"search": {"min_minutes": 2, "max_minutes": 90}, "timezone": "Asia/Kolkata", "upload_slots": ["18:30", "12:30", "21:00"]}


def item(license="creativeCommon", duration="PT10M", live="none"):
    return {"status": {"license": license}, "contentDetails": {"duration": duration}, "snippet": {"liveBroadcastContent": live}}


def test_iso_duration():
    assert guards.iso_duration("PT1H2M3S") == 3723
    assert guards.iso_duration("PT45S") == 45
    assert guards.iso_duration("P1DT1M") == 86460
    assert guards.iso_duration("garbage") == 0


def test_only_creative_commons_and_not_live():
    assert guards.eligible(item(), CH) == (True, "ok")
    assert guards.eligible(item(license="youtube"), CH)[0] is False
    assert guards.eligible(item(live="live"), CH)[0] is False
    assert guards.eligible(item(duration="PT1M"), CH)[0] is False
    assert guards.eligible(item(duration="PT2H"), CH)[0] is False


def test_fix_clip_rules():
    base = {"start": 10, "end": 40, "spoiler": False, "graphic_first_7s": False}
    assert guards.fix_clip(dict(base, spoiler=True), 100) is None
    moved = guards.fix_clip(dict(base, graphic_first_7s=True), 100)
    assert moved["start"] == 17 and moved["end"] == 40 and moved["graphic_first_7s"] is False
    assert guards.fix_clip(dict(base, end=25, graphic_first_7s=True), 100) is None  # too short after the shift
    assert guards.fix_clip(dict(base, end=200), 100)["end"] == 70  # clamped to source, then to 60 s
    assert guards.fix_clip(dict(base, start=-5, end=30), 100)["start"] == 0


def test_overlap_and_repetition():
    assert guards.overlap((0, 10), (5, 15)) == 0.5
    assert guards.overlap((0, 10), (20, 30)) == 0
    recent = ["GTA 6 car flies off the pier"]
    assert guards.pick_titles(["GTA 6 car flies off the pier!", "Cops chase ends in the ocean"], recent) == ["Cops chase ends in the ocean"]


def test_credits_always_in_description():
    cc = {"id": "abcdefghijk", "license": "creativeCommon", "title": "Gameplay", "src_channel_title": "Creator"}
    own = {"id": "own_x", "license": "own", "title": "Mine", "src_channel_title": "Me"}
    desc = guards.description("Wild chase.", ["#GTA6"], [cc, own], ["Music: Track by Artist"])
    assert 'Clip: "Gameplay" by Creator - https://youtu.be/abcdefghijk' in desc
    assert "Music: Track by Artist" in desc and "#GTA6" in desc
    assert guards.has_credits(desc, [cc, own])
    assert not guards.has_credits("no credits", [cc])
    assert guards.has_credits("anything", [own])  # your own footage needs no credit


def test_clean_title():
    assert guards.clean_title("  <Best>   jump  ") == "Best jump"
    assert len(guards.clean_title("x" * 300)) == 100


def test_next_slot_skips_taken_and_past():
    tz = ZoneInfo("Asia/Kolkata")
    now = datetime(2026, 11, 20, 12, 28, tzinfo=tz).timestamp()  # 2 min before 12:30: too close
    first = guards.next_slot(CH, [], now)
    assert datetime.fromtimestamp(first, tz).strftime("%H:%M") == "18:30"
    second = guards.next_slot(CH, [first], now)
    assert datetime.fromtimestamp(second, tz).strftime("%H:%M") == "21:00"
    third = guards.next_slot(CH, [first, second], now)
    assert datetime.fromtimestamp(third, tz).strftime("%d %H:%M") == "21 12:30"
    with pytest.raises(RuntimeError):
        guards.next_slot(dict(CH, upload_slots=[]), [], now)
