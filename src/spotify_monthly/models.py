"""Data types shared by the engine, the store, the Spotify adapter and the runner.

All are frozen dataclasses: immutable and compared by value, which the engine
tests rely on.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


@dataclass(frozen=True)
class LikedSong:
    uri: str
    added_at: datetime  # timezone-aware, UTC as Spotify sends it
    title: str
    artists: str  # comma-separated names
    album: str


@dataclass(frozen=True)
class Playlist:
    """One entry of the owner's playlist list (GET /me/playlists)."""

    id: str
    name: str
    owner_id: str
    description: str | None
    item_count: int | None  # from the list: for display only, it can be stale


class MonthState(StrEnum):
    OPEN = "open"
    LOCKED = "locked"
    DELETED = "deleted"


@dataclass(frozen=True)
class MonthRecord:
    month: str  # "YYYY-MM"
    playlist_id: str | None  # None only for a pre-app month with several name matches
    state: MonthState
    created_by_app: bool


# Engine actions. Each applies to the month of the plan it belongs to.


@dataclass(frozen=True)
class Create:
    """Create the month's playlist with its name and marker description."""


@dataclass(frozen=True)
class Adopt:
    """Start tracking an existing playlist. locked=True records it as Locked."""

    playlist_id: str
    locked: bool = False


@dataclass(frozen=True)
class Sync:
    """Make the playlist's songs equal the desired list, in order."""

    uris: tuple[str, ...]


@dataclass(frozen=True)
class Lock:
    """Mark the month Locked. Applied only if this run's Sync succeeded."""


@dataclass(frozen=True)
class MarkDeleted:
    """The open month's playlist is gone from the owner's playlist list."""


@dataclass(frozen=True)
class RecordPreApp:
    """Record a past month's playlist made before this app, as Locked."""

    playlist_id: str | None  # None when several playlists share the name


@dataclass(frozen=True)
class Warn:
    message: str


Action = Create | Adopt | Sync | Lock | MarkDeleted | RecordPreApp | Warn
