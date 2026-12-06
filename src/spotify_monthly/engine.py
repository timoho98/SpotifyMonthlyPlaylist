"""The sync planner. Pure: no I/O, no clock, no database.

Given what the app knows (liked songs, month records, the owner's playlist
list), it returns what to do for each month. The runner carries the plan out.
The rules are the "Engine rules" table in the design doc, applied first match
wins, one month at a time.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from .errors import duplicate_names_warning
from .models import (
    Action,
    Adopt,
    Create,
    LikedSong,
    Lock,
    MarkDeleted,
    MonthRecord,
    MonthState,
    Playlist,
    RecordPreApp,
    Sync,
    Warn,
)
from .months import is_past, month_key, month_name, parse_marker, parse_month_name


@dataclass(frozen=True)
class MonthPlan:
    month: str  # "YYYY-MM"
    actions: tuple[Action, ...]


def desired_uris(songs: Iterable[LikedSong]) -> tuple[str, ...]:
    """Oldest like first; a repeated URI is kept once, at its first like."""
    seen: set[str] = set()
    out: list[str] = []
    for song in sorted(songs, key=lambda s: s.added_at):  # stable for equal times
        if song.uri not in seen:
            seen.add(song.uri)
            out.append(song.uri)
    return tuple(out)


def needs_item_count(
    records: Mapping[str, MonthRecord], playlists: Sequence[Playlist], owner_id: str
) -> list[str]:
    """IDs of marked playlists with no month record: the runner reads their real
    song count by ID (the list's count can be stale) so rules 6-9 can tell
    empty from not empty."""
    return [
        p.id
        for p in playlists
        if p.owner_id == owner_id
        and (key := parse_marker(p.description)) is not None
        and key not in records
    ]


def plan(
    *,
    liked: Sequence[LikedSong],
    records: Mapping[str, MonthRecord],
    playlists: Sequence[Playlist],
    playlists_complete: bool,
    item_counts: Mapping[str, int],
    owner_id: str,
    tz: ZoneInfo,
    now: datetime,
    managed_since: str | None,
    backfill: bool = False,
) -> list[MonthPlan]:
    """One MonthPlan per month that needs something done, oldest month first."""
    songs_by_month: dict[str, list[LikedSong]] = defaultdict(list)
    for song in liked:
        songs_by_month[month_key(song.added_at, tz)].append(song)

    listed_ids = {p.id for p in playlists}
    marked: dict[str, list[Playlist]] = defaultdict(list)
    named: dict[str, list[Playlist]] = defaultdict(list)  # unmarked name matches
    for p in playlists:
        if p.owner_id != owner_id:
            continue
        marker_month = parse_marker(p.description)
        if marker_month is not None:
            # A marked playlist belongs to its marker's month, whatever its name.
            marked[marker_month].append(p)
        elif (name_month := parse_month_name(p.name)) is not None:
            named[name_month].append(p)

    current = month_key(now, tz)
    months = sorted(set(songs_by_month) | set(records) | set(marked) | set(named))

    plans = []
    for month in months:
        actions = _month_actions(
            month=month,
            record=records.get(month),
            songs=songs_by_month.get(month, []),
            marked=marked.get(month, []),
            named=named.get(month, []),
            listed_ids=listed_ids,
            playlists_complete=playlists_complete,
            item_counts=item_counts,
            is_current=month == current,
            past=is_past(month, now, tz),
            managed_since=managed_since,
            backfill=backfill,
        )
        if actions:
            plans.append(MonthPlan(month, actions))
    return plans


def _month_actions(
    *,
    month: str,
    record: MonthRecord | None,
    songs: list[LikedSong],
    marked: list[Playlist],
    named: list[Playlist],
    listed_ids: set[str],
    playlists_complete: bool,
    item_counts: Mapping[str, int],
    is_current: bool,
    past: bool,
    managed_since: str | None,
    backfill: bool,
) -> tuple[Action, ...]:
    def sync() -> Sync:
        return Sync(desired_uris(songs))

    # Rules 1-4: the month has a record.
    if record is not None:
        if record.playlist_id is None or record.state == MonthState.DELETED:
            return ()  # rule 1
        gone = playlists_complete and record.playlist_id not in listed_ids
        if record.state == MonthState.LOCKED:
            # Rule 1b: a locked playlist is never changed, but one the app made is
            # still watched, so deleting it shows up on the page with Restore.
            return (MarkDeleted(),) if gone and record.created_by_app else ()  # rule 1b
        if gone:
            return (MarkDeleted(),)  # rule 2
        if past:
            return (sync(), Lock())  # rule 4
        return (sync(),)  # rule 3

    # Rules 5-9: no record, marked playlists (crash or lost-database recovery).
    if len(marked) >= 2:
        return (Warn(duplicate_names_warning(month_name(month))),)  # rule 5
    if len(marked) == 1:
        pid = marked[0].id
        # An unknown count is treated as not empty: never refill what may be full.
        empty = item_counts.get(pid) == 0
        if not past:
            return (Adopt(pid), sync())  # rules 6 and 8
        if empty:
            return (Adopt(pid), sync(), Lock())  # rule 7
        return (Adopt(pid, locked=True),)  # rule 9

    # Months after the current one: nothing (only a hand-made future name can get here).
    if not past and not is_current:
        return ()

    # Rules 10-12: unmarked playlists with this month's exact name.
    if named:
        if past:
            pid = named[0].id if len(named) == 1 else None
            return (RecordPreApp(pid),)  # rule 10
        if len(named) == 1:
            return (Adopt(named[0].id), sync())  # rule 11
        return (Warn(duplicate_names_warning(month_name(month))),)  # rule 12

    # Rules 13-15: nothing found.
    if not songs:  # pragma: no cover  (a month only gets here if it has likes)
        return ()  # rule 15
    if is_current:
        return (Create(), sync())  # rule 13
    if backfill or (managed_since is not None and month >= managed_since):
        return (Create(), sync(), Lock())  # rule 14
    return ()  # rule 15


def preview(**kwargs) -> list[tuple[str, int]]:
    """Backfill preview: (month, song count) for each month that rule 14 would
    create only because the backfill flag is set. Takes plan()'s arguments
    except backfill."""
    normal = {p.month for p in plan(**kwargs, backfill=False) if Create() in p.actions}
    out = []
    for p in plan(**kwargs, backfill=True):
        if Create() in p.actions and p.month not in normal:
            sync = next(a for a in p.actions if isinstance(a, Sync))
            out.append((p.month, len(sync.uris)))
    return out
