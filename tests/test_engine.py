"""One or more tests per engine rule (design doc, "Engine rules")."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from spotify_monthly import engine
from spotify_monthly.models import (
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
from spotify_monthly.months import description

LA = ZoneInfo("America/Los_Angeles")
OWNER = "owner"
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=LA)  # current month: 2026-12
MANAGED = "2026-12"


def like(uri: str, y: int, mo: int, d: int = 10, h: int = 12, mi: int = 0) -> LikedSong:
    return LikedSong(f"spotify:track:{uri}", datetime(y, mo, d, h, mi, tzinfo=LA), uri, "A", "B")


def pl(pid: str, name: str, desc: str | None = None, owner: str = OWNER) -> Playlist:
    return Playlist(pid, name, owner, desc, None)


def rec(month: str, pid: str | None, state=MonthState.OPEN, by_app=True) -> MonthRecord:
    return MonthRecord(month, pid, state, by_app)


def run(
    liked=(),
    records=(),
    playlists=(),
    *,
    complete=True,
    counts=None,
    now=NOW,
    managed_since=MANAGED,
    backfill=False,
):
    plans = engine.plan(
        liked=list(liked),
        records={r.month: r for r in records},
        playlists=list(playlists),
        playlists_complete=complete,
        item_counts=counts or {},
        owner_id=OWNER,
        tz=LA,
        now=now,
        managed_since=managed_since,
        backfill=backfill,
    )
    return {p.month: p.actions for p in plans}


def uris(*names: str) -> Sync:
    return Sync(tuple(f"spotify:track:{n}" for n in names))


# Rule 1: Locked or Deleted records are never touched.


@pytest.mark.parametrize("state", [MonthState.LOCKED, MonthState.DELETED])
def test_rule1_locked_and_deleted_do_nothing(state):
    out = run([like("a", 2026, 12)], [rec("2026-12", "p1", state)], [pl("p1", "December '26")])
    assert out == {}


def test_rule1b_locked_app_month_missing_from_list_is_marked_deleted():
    out = run([like("a", 2026, 11)], [rec("2026-11", "p1", MonthState.LOCKED)], [])
    assert out == {"2026-11": (MarkDeleted(),)}


def test_rule1b_skipped_when_list_incomplete():
    out = run([like("a", 2026, 11)], [rec("2026-11", "p1", MonthState.LOCKED)], [], complete=False)
    assert out == {}


def test_rule1b_pre_app_playlist_missing_from_list_is_not_watched():
    records = [rec("2025-01", "p1", MonthState.LOCKED, by_app=False)]
    assert run([like("a", 2025, 1)], records, []) == {}


def test_rule1_pre_app_locked_without_id_does_nothing():
    out = run([like("a", 2025, 1)], [rec("2025-01", None, MonthState.LOCKED, by_app=False)])
    assert out == {}


# Rule 2: open month whose playlist is gone from a complete list.


def test_rule2_open_month_missing_from_list_is_marked_deleted():
    out = run([like("a", 2026, 12)], [rec("2026-12", "p1")], [pl("p9", "Other")])
    assert out == {"2026-12": (MarkDeleted(),)}


def test_rule2_skipped_when_list_incomplete():
    out = run([like("a", 2026, 12)], [rec("2026-12", "p1")], [], complete=False)
    assert out == {"2026-12": (uris("a"),)}


# Rules 3 and 4: open month in the list.


def test_rule3_current_open_month_syncs():
    out = run([like("a", 2026, 12)], [rec("2026-12", "p1")], [pl("p1", "Renamed by owner")])
    assert out == {"2026-12": (uris("a"),)}


def test_rule3_open_month_with_every_like_removed_syncs_to_empty():
    out = run([], [rec("2026-12", "p1")], [pl("p1", "December '26")])
    assert out == {"2026-12": (Sync(()),)}


def test_rule4_past_open_month_syncs_then_locks():
    out = run([like("a", 2026, 11)], [rec("2026-11", "p1")], [pl("p1", "November '26")])
    assert out == {"2026-11": (uris("a"), Lock())}


def test_rule4_month_end_boundary():
    records, playlists = [rec("2026-11", "p1")], [pl("p1", "November '26")]
    just_before = datetime(2026, 11, 30, 23, 59, 59, tzinfo=LA)
    at_end = datetime(2026, 12, 1, 0, 0, tzinfo=LA)
    assert run([], records, playlists, now=just_before) == {"2026-11": (Sync(()),)}
    assert run([], records, playlists, now=at_end) == {"2026-11": (Sync(()), Lock())}


def test_last_minute_like_counts_for_the_month_it_was_liked():
    # Liked 23:59 on 30 November; the 00:00 run on 1 December creates, fills and locks.
    out = run(
        [like("late", 2026, 11, 30, 23, 59)],
        now=datetime(2026, 12, 1, 0, 0, tzinfo=LA),
        managed_since="2026-11",
    )
    assert out == {"2026-11": (Create(), uris("late"), Lock())}


# Rule 5: two or more marked playlists for one month.


def test_rule5_two_marked_playlists_warn():
    d = description("2026-12")
    out = run([like("a", 2026, 12)], [], [pl("p1", "December '26", d), pl("p2", "Copy", d)])
    assert out == {
        "2026-12": (Warn('Two playlists are named "December \'26". Rename or delete one.'),)
    }


# Rules 6-9: exactly one marked playlist and no record (recovery).


def test_rule6_marked_empty_current_adopts_and_syncs():
    out = run(
        [like("a", 2026, 12)], [], [pl("p1", "December '26", description("2026-12"))],
        counts={"p1": 0},
    )  # fmt: skip
    assert out == {"2026-12": (Adopt("p1"), uris("a"))}


def test_rule7_marked_empty_past_adopts_syncs_locks():
    out = run(
        [like("a", 2026, 10)], [], [pl("p1", "October '26", description("2026-10"))],
        counts={"p1": 0},
    )  # fmt: skip
    assert out == {"2026-10": (Adopt("p1"), uris("a"), Lock())}


def test_rule8_marked_not_empty_current_adopts_and_syncs():
    out = run(
        [like("a", 2026, 12)], [], [pl("p1", "December '26", description("2026-12"))],
        counts={"p1": 5},
    )  # fmt: skip
    assert out == {"2026-12": (Adopt("p1"), uris("a"))}


def test_rule9_marked_not_empty_past_adopts_as_locked():
    out = run(
        [like("a", 2026, 10)], [], [pl("p1", "October '26", description("2026-10"))],
        counts={"p1": 5},
    )  # fmt: skip
    assert out == {"2026-10": (Adopt("p1", locked=True),)}


def test_rule9_unknown_count_is_treated_as_not_empty():
    out = run([like("a", 2026, 10)], [], [pl("p1", "October '26", description("2026-10"))])
    assert out == {"2026-10": (Adopt("p1", locked=True),)}


def test_marker_wins_over_a_renamed_playlist():
    # Renamed in Spotify, still carries October's marker.
    out = run(
        [like("a", 2026, 10)], [], [pl("p1", "Fall vibes", description("2026-10"))],
        counts={"p1": 3},
    )  # fmt: skip
    assert out == {"2026-10": (Adopt("p1", locked=True),)}


def test_marked_playlist_with_another_months_name_is_not_a_name_match():
    # Named "November '26" but marked for October: it belongs to October only.
    p = pl("p1", "November '26", description("2026-10"))
    out = run([like("a", 2026, 11)], [], [p], counts={"p1": 3}, managed_since="2026-11")
    assert out["2026-11"] == (Create(), uris("a"), Lock())
    assert out["2026-10"] == (Adopt("p1", locked=True),)


def test_marked_playlist_owned_by_someone_else_is_ignored():
    p = pl("p1", "December '26", description("2026-12"), owner="someone")
    out = run([like("a", 2026, 12)], [], [p], counts={"p1": 0})
    assert out == {"2026-12": (Create(), uris("a"))}


# Rules 10-12: unmarked name matches and no record.


def test_rule10_past_name_match_recorded_as_pre_app():
    out = run([like("a", 2025, 5)], [], [pl("p1", "May '25")])
    assert out == {"2025-05": (RecordPreApp("p1"),)}


def test_rule10_past_name_match_without_likes_still_recorded():
    assert run([], [], [pl("p1", "May '25")]) == {"2025-05": (RecordPreApp("p1"),)}


def test_rule10_two_past_name_matches_recorded_without_id():
    out = run([], [], [pl("p1", "May '25"), pl("p2", "May '25")])
    assert out == {"2025-05": (RecordPreApp(None),)}


def test_rule10_name_must_match_exactly():
    out = run([], [], [pl("p1", "may '25"), pl("p2", "May ’25"), pl("p3", "9/10/23")])
    assert out == {}


def test_rule10_other_owners_playlists_ignored():
    assert run([], [], [pl("p1", "May '25", owner="friend")]) == {}


def test_rule11_current_hand_made_playlist_adopted_and_synced():
    out = run([like("a", 2026, 12)], [], [pl("p1", "December '26")])
    assert out == {"2026-12": (Adopt("p1"), uris("a"))}


def test_rule12_two_current_name_matches_warn():
    out = run([like("a", 2026, 12)], [], [pl("p1", "December '26"), pl("p2", "December '26")])
    assert out == {
        "2026-12": (Warn('Two playlists are named "December \'26". Rename or delete one.'),)
    }


# Rules 13-15: nothing found.


def test_rule13_current_month_with_likes_is_created():
    out = run([like("b", 2026, 12, 5), like("a", 2026, 12, 1)])
    assert out == {"2026-12": (Create(), uris("a", "b"))}


def test_rule14_past_month_at_managed_since_is_created_and_locked():
    out = run([like("a", 2026, 11)], managed_since="2026-11")
    assert out == {"2026-11": (Create(), uris("a"), Lock())}


def test_rule14_past_month_before_managed_since_needs_backfill():
    assert run([like("a", 2025, 6)]) == {}
    out = run([like("a", 2025, 6)], backfill=True)
    assert out == {"2025-06": (Create(), uris("a"), Lock())}


def test_rule14_without_managed_since_only_backfill_creates_past_months():
    assert run([like("a", 2026, 11)], managed_since=None) == {}
    assert "2026-11" in run([like("a", 2026, 11)], managed_since=None, backfill=True)


def test_rule15_month_without_likes_or_playlist_gets_nothing():
    assert run([], backfill=True) == {}


def test_future_hand_made_name_is_ignored():
    assert run([], [], [pl("p1", "March '27")]) == {}


# Ordering and desired list.


def test_desired_list_is_oldest_first_and_keeps_first_like_of_a_repeat():
    songs = [
        like("c", 2026, 12, 3),
        like("a", 2026, 12, 1),
        like("b", 2026, 12, 2),
        like("a", 2026, 12, 4),  # same URI again (should not happen, kept once)
    ]
    assert engine.desired_uris(songs) == uris("a", "b", "c").uris


def test_months_are_planned_oldest_first():
    plans = engine.plan(
        liked=[like("b", 2026, 12), like("a", 2026, 11)],
        records={},
        playlists=[],
        playlists_complete=True,
        item_counts={},
        owner_id=OWNER,
        tz=LA,
        now=NOW,
        managed_since="2026-11",
    )
    assert [p.month for p in plans] == ["2026-11", "2026-12"]


def test_months_follow_the_configured_timezone():
    # 06:30 UTC on 1 December is 22:30 on 30 November in LA.
    song = LikedSong("spotify:track:x", datetime(2026, 12, 1, 6, 30, tzinfo=UTC), "x", "", "")
    out = run([song], managed_since="2026-11")
    assert set(out) == {"2026-11"}


def test_timezone_change_does_not_touch_locked_months():
    # A song that moves months under a new timezone does not reopen a locked month.
    song = LikedSong("spotify:track:x", datetime(2026, 11, 1, 6, 30, tzinfo=UTC), "x", "", "")
    records = [rec("2026-10", "p1", MonthState.LOCKED), rec("2026-11", "p2", MonthState.LOCKED)]
    playlists = [pl("p1", "October '26"), pl("p2", "November '26")]
    for tz in (LA, ZoneInfo("Europe/London")):
        plans = engine.plan(
            liked=[song], records={r.month: r for r in records}, playlists=playlists,
            playlists_complete=True, item_counts={}, owner_id=OWNER, tz=tz, now=NOW,
            managed_since="2026-10",
        )  # fmt: skip
        assert plans == []


def test_planning_twice_gives_the_same_plan():
    args = ([like("a", 2026, 12)], [rec("2026-12", "p1")], [pl("p1", "December '26")])
    assert run(*args) == run(*args)


# needs_item_count


def test_needs_item_count_lists_marked_playlists_without_records():
    playlists = [
        pl("p1", "October '26", description("2026-10")),  # no record -> needed
        pl("p2", "November '26", description("2026-11")),  # has a record
        pl("p3", "May '25"),  # unmarked
        pl("p4", "December '26", description("2026-12"), owner="friend"),
    ]
    records = {"2026-11": rec("2026-11", "p2")}
    assert engine.needs_item_count(records, playlists, OWNER) == ["p1"]


# preview


def preview(liked, playlists=(), records=(), managed_since=MANAGED):
    return engine.preview(
        liked=list(liked), records={r.month: r for r in records}, playlists=list(playlists),
        playlists_complete=True, item_counts={}, owner_id=OWNER, tz=LA, now=NOW,
        managed_since=managed_since,
    )  # fmt: skip


def test_preview_lists_missing_past_months_with_counts():
    liked = [
        like("a", 2018, 3),  # before the old scripts started
        like("b", 2022, 3),  # a gap month
        like("c", 2025, 6),
        like("d", 2025, 6, 11),
        like("e", 2025, 5),  # has an old playlist
        like("f", 2026, 12),  # current month: normal create, not backfill
    ]
    out = preview(liked, [pl("p1", "May '25")])
    assert out == [("2018-03", 1), ("2022-03", 1), ("2025-06", 2)]


def test_preview_excludes_months_that_already_have_records():
    liked = [like("a", 2025, 6)]
    assert preview(liked, records=[rec("2025-06", "p1", MonthState.LOCKED)]) == []


def test_preview_after_recreate_shows_the_month_again():
    # Recreate deletes the record; a month before managed_since then needs backfill.
    assert preview([like("a", 2025, 6)]) == [("2025-06", 1)]
