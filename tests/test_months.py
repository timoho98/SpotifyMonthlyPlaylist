from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from spotify_monthly import months as m

LA = ZoneInfo("America/Los_Angeles")


def utc(*args) -> datetime:
    return datetime(*args, tzinfo=UTC)


# month_key


def test_last_minute_of_year_local_is_december():
    # 23:59 on 31 December in LA is 07:59 on 1 January UTC.
    assert m.month_key(utc(2027, 1, 1, 7, 59), LA) == "2026-12"


def test_first_minute_of_year_local_is_january():
    assert m.month_key(utc(2027, 1, 1, 8, 0), LA) == "2027-01"


def test_last_minute_of_month_in_summer_time():
    # 23:59 on 31 July (UTC-7) is 06:59 on 1 August UTC.
    assert m.month_key(utc(2026, 8, 1, 6, 59), LA) == "2026-07"
    assert m.month_key(utc(2026, 8, 1, 7, 0), LA) == "2026-08"


def test_daylight_saving_change_days_stay_in_their_month():
    # Spring forward 8 March 2026, fall back 1 November 2026.
    assert m.month_key(utc(2026, 3, 8, 10, 30), LA) == "2026-03"
    assert m.month_key(utc(2026, 11, 1, 9, 30), LA) == "2026-11"
    # Midnight local on 1 November is still UTC-7 (the change is at 02:00).
    assert m.month_key(utc(2026, 11, 1, 6, 59), LA) == "2026-10"
    assert m.month_key(utc(2026, 11, 1, 7, 0), LA) == "2026-11"


def test_naive_timestamp_rejected():
    with pytest.raises(ValueError):
        m.month_key(datetime(2026, 12, 1), LA)


def test_parse_added_at():
    assert m.parse_added_at("2016-02-24T07:20:45Z") == utc(2016, 2, 24, 7, 20, 45)
    with pytest.raises(ValueError):
        m.parse_added_at("2016-02-24T07:20:45")


# month_end and is_past


def test_month_end_is_first_instant_of_next_month():
    assert m.month_end("2026-12", LA) == datetime(2027, 1, 1, tzinfo=LA)
    assert m.month_end("2026-02", LA) == datetime(2026, 3, 1, tzinfo=LA)


def test_is_past_exactly_at_month_end():
    end = m.month_end("2026-12", LA)  # 08:00 UTC on 1 January 2027
    assert m.is_past("2026-12", end, LA)
    assert not m.is_past("2026-12", utc(2027, 1, 1, 7, 59, 59), LA)
    assert m.is_past("2026-12", utc(2027, 1, 1, 8, 0), LA)


def test_is_past_needs_aware_now():
    with pytest.raises(ValueError):
        m.is_past("2026-12", datetime(2027, 1, 2), LA)


def test_next_month():
    assert m.next_month("2026-11") == "2026-12"
    assert m.next_month("2026-12") == "2027-01"


# Names


@pytest.mark.parametrize(
    ("key", "name"),
    [("2026-12", "December '26"), ("2025-05", "May '25"), ("2019-07", "July '19"),
     ("2005-01", "January '05")],
)  # fmt: skip
def test_name_round_trip(key, name):
    assert m.month_name(key) == name
    assert m.parse_month_name(name) == key


@pytest.mark.parametrize(
    "name",
    ["may '25", "May 25", "May ’25", "May '2025", "9/10/23", " May '25", "May '25 ",
     "Mayo '25", "", "December '26 (2)"],
)  # fmt: skip
def test_invalid_names(name):
    assert m.parse_month_name(name) is None


@pytest.mark.parametrize("key", ["2026-13", "2026-00", "26-12", "2026-1", "2026/12", ""])
def test_bad_keys_rejected(key):
    with pytest.raises(ValueError):
        m.month_name(key)


# Markers and descriptions


def test_marker_round_trip():
    desc = m.description("2026-12")
    assert desc == "Songs I liked in December 2026. Updated automatically. [smp:2026-12]"
    assert m.parse_marker(desc) == "2026-12"


def test_marker_survives_html_escaping():
    escaped = "Songs I liked in December 2026. Updated &amp; more. &#91;smp:2026-12&#93;"
    assert m.parse_marker(escaped) == "2026-12"


@pytest.mark.parametrize(
    "desc", [None, "", "Just a playlist", "[smp:2026-13]", "[smp:26-12]", "smp:2026-12"]
)
def test_no_marker(desc):
    assert m.parse_marker(desc) is None
