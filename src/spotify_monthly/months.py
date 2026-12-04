"""Month keys, names and markers. Pure functions, no I/O.

A month key is "YYYY-MM". Months are local to the configured timezone: a song
belongs to the month that contains its added_at in that timezone.
"""

import html
import re
from datetime import datetime
from zoneinfo import ZoneInfo

MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip

_KEY = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
# Straight apostrophe only, exact case, nothing before or after.
_NAME = re.compile(r"^(" + "|".join(MONTH_NAMES) + r") '(\d\d)$")
_MARKER = re.compile(r"\[smp:(\d{4}-(?:0[1-9]|1[0-2]))\]")


def _split(key: str) -> tuple[int, int]:
    m = _KEY.match(key)
    if not m:
        raise ValueError(f"not a month key: {key!r}")
    return int(m.group(1)), int(m.group(2))


def month_key(added_at: datetime, tz: ZoneInfo) -> str:
    """The month a timestamp falls in, in timezone tz."""
    if added_at.tzinfo is None:
        raise ValueError("added_at must be timezone-aware (Spotify sends UTC)")
    local = added_at.astimezone(tz)
    return f"{local.year:04d}-{local.month:02d}"


def parse_added_at(value: str) -> datetime:
    """Parses Spotify's added_at, for example '2016-02-24T07:20:45Z'."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError(f"added_at has no timezone: {value!r}")
    return parsed


def month_name(key: str) -> str:
    """'2026-12' -> "December '26"."""
    year, month = _split(key)
    return f"{MONTH_NAMES[month - 1]} '{year % 100:02d}"


def parse_month_name(name: str) -> str | None:
    """ "December '26" -> '2026-12'. Years are read as 2000-2099."""
    m = _NAME.match(name)
    if not m:
        return None
    return f"20{m.group(2)}-{MONTH_NAMES.index(m.group(1)) + 1:02d}"


def next_month(key: str) -> str:
    year, month = _split(key)
    return f"{year + 1:04d}-01" if month == 12 else f"{year:04d}-{month + 1:02d}"


def month_start(key: str, tz: ZoneInfo) -> datetime:
    """The first instant of the month, in tz."""
    year, month = _split(key)
    return datetime(year, month, 1, tzinfo=tz)


def month_end(key: str, tz: ZoneInfo) -> datetime:
    """The first instant of the next month, in tz."""
    return month_start(next_month(key), tz)


def is_past(key: str, now: datetime, tz: ZoneInfo) -> bool:
    """True once the month has fully ended at `now`."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return month_end(key, tz) <= now


def marker(key: str) -> str:
    _split(key)
    return f"[smp:{key}]"


def parse_marker(description: str | None) -> str | None:
    """The month in a playlist description's marker, or None if it has none."""
    if not description:
        return None
    m = _MARKER.search(html.unescape(description))
    return m.group(1) if m else None


def description(key: str) -> str:
    """The description the app gives every playlist it creates."""
    year, month = _split(key)
    return f"Songs I liked in {MONTH_NAMES[month - 1]} {year}. Updated automatically. {marker(key)}"
