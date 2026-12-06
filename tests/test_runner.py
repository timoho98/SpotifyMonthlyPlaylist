"""Runner integration tests: real engine, store and token cache; fake Spotify."""

import asyncio
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from spotify_monthly.alerts import Alerts
from spotify_monthly.auth import TokenProvider
from spotify_monthly.errors import AuthRevoked
from spotify_monthly.models import LikedSong, MonthState
from spotify_monthly.months import description
from spotify_monthly.runner import RestoreResult, Runner, StartResult
from spotify_monthly.store import MonthRow

from .fakes import FakeAccounts, SimulatedCrash

LA = ZoneInfo("America/Los_Angeles")


def like(uri, y, mo, d=10, h=12, mi=0) -> LikedSong:
    return LikedSong(
        f"spotify:track:{uri}", datetime(y, mo, d, h, mi, tzinfo=LA).astimezone(UTC), uri, "A", "B"
    )


def t(*names) -> list[str]:
    return [f"spotify:track:{n}" for n in names]


class SentAlerts:
    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    def __call__(self, url, title, body):
        self.sent.append((title, body))
        return True


@pytest.fixture
def accounts():
    return FakeAccounts()


@pytest.fixture
def sent():
    return SentAlerts()


@pytest.fixture
async def runner(store, spotify, accounts, sent, config, clock):
    await store.save_token("refresh", "owner", "Owner", clock())
    await store.set_meta("managed_since", "2026-12")
    tokens = TokenProvider(store, accounts, clock)
    return Runner(store, spotify, tokens, Alerts("json://x", send=sent), config, clock)


async def last_run(store):
    return (await store.recent_runs(limit=1))[0]


def find(spotify, name):
    return [p for p in spotify.playlists.values() if p.name == name]


# Normal operation


async def test_first_run_creates_and_fills_the_current_month(runner, spotify, store):
    spotify.liked = [like("b", 2026, 12, 5), like("a", 2026, 12, 1)]
    await runner.run("manual")
    (p,) = find(spotify, "December '26")
    assert p.uris == t("a", "b")
    assert p.description == description("2026-12")
    run = await last_run(store)
    assert run.result == "ok"
    assert run.summary == "December '26: created, +2 / -0"
    row = (await store.month_rows())["2026-12"]
    assert (row.state, row.created_by_app, row.song_count) == (MonthState.OPEN, True, 2)


async def test_second_run_makes_no_writes(runner, spotify, store):
    spotify.liked = [like("a", 2026, 12)]
    await runner.run("manual")
    spotify.calls.clear()
    await runner.run("manual")
    assert spotify.calls == []
    assert (await last_run(store)).summary == "No changes"


async def test_new_song_is_appended_not_replaced(runner, spotify, store):
    spotify.liked = [like("a", 2026, 12, 1)]
    await runner.run("manual")
    spotify.liked.append(like("b", 2026, 12, 2))
    spotify.calls.clear()
    await runner.run("manual")
    (p,) = find(spotify, "December '26")
    assert spotify.calls == [("append_items", p.id, 1)]
    assert p.uris == t("a", "b")


async def test_unliked_and_hand_added_songs_are_removed(runner, spotify, store):
    spotify.liked = [like("a", 2026, 12, 1), like("b", 2026, 12, 2)]
    await runner.run("manual")
    (p,) = find(spotify, "December '26")
    p.uris.append("spotify:track:by-hand")
    spotify.liked = [like("b", 2026, 12, 2)]
    await runner.run("manual")
    assert p.uris == t("b")
    assert (await last_run(store)).summary == "December '26: +0 / -2"


async def test_hand_made_playlist_for_current_month_is_adopted(runner, spotify, store):
    pid = spotify.add_playlist("December '26", uris=t("x"))
    spotify.liked = [like("a", 2026, 12)]
    await runner.run("manual")
    assert spotify.playlists[pid].uris == t("a")
    assert len(find(spotify, "December '26")) == 1
    row = (await store.month_rows())["2026-12"]
    assert (row.playlist_id, row.created_by_app) == (pid, False)


# Month end


async def test_month_locks_only_after_a_run_that_starts_after_month_end(
    runner, spotify, store, clock
):
    spotify.liked = [like("a", 2026, 12)]
    clock.now = datetime(2026, 12, 31, 23, 59, tzinfo=LA)
    await runner.run("manual")
    assert (await store.month_rows())["2026-12"].state is MonthState.OPEN
    clock.now = datetime(2027, 1, 1, 0, 0, tzinfo=LA)
    await runner.run("scheduled")
    assert (await store.month_rows())["2026-12"].state is MonthState.LOCKED


async def test_last_minute_like_is_created_filled_and_locked_by_midnight_run(
    runner, spotify, store, clock
):
    await store.set_meta("managed_since", "2026-11")
    spotify.liked = [like("late", 2026, 11, 30, 23, 59)]
    clock.now = datetime(2026, 12, 1, 0, 0, tzinfo=LA)
    await runner.run("scheduled")
    (p,) = find(spotify, "November '26")
    assert p.uris == t("late")
    assert (await store.month_rows())["2026-11"].state is MonthState.LOCKED
    assert (await last_run(store)).summary == "November '26: created, +1 / -0, locked"


async def test_locked_month_is_never_written_again(runner, spotify, store, clock):
    await store.set_meta("managed_since", "2026-11")
    spotify.liked = [like("a", 2026, 11)]
    await runner.run("manual")  # 15 Dec: creates, fills and locks November
    (p,) = find(spotify, "November '26")
    spotify.liked = []  # un-liked after the lock
    spotify.calls.clear()
    await runner.run("manual")
    assert spotify.calls == []
    assert p.uris == t("a")


# Crash recovery


async def test_crash_after_create_is_finished_by_next_run_without_duplicate(runner, spotify, store):
    spotify.liked = [like("a", 2026, 12)]
    spotify.crash_after_create = True
    with pytest.raises(SimulatedCrash):
        await runner.run("manual")
    spotify.crash_after_create = False
    # The record was saved right after the create; the next run just fills it.
    await runner.run("manual")
    (p,) = find(spotify, "December '26")
    assert p.uris == t("a")


async def test_lost_record_after_create_is_recovered_by_marker(runner, spotify, store):
    # As if the process died between Spotify creating the playlist and the save.
    pid = spotify.add_playlist("December '26", description("2026-12"))
    spotify.liked = [like("a", 2026, 12)]
    await runner.run("manual")
    assert spotify.playlists[pid].uris == t("a")
    assert len(find(spotify, "December '26")) == 1
    assert (await store.month_rows())["2026-12"].created_by_app


async def test_lost_database_keeps_full_past_playlists_as_they_are(runner, spotify, store):
    # Marked October playlist with songs, no record: stale list count says 0,
    # the real count by ID says 2. It must be kept, not refilled.
    pid = spotify.add_playlist("October '26", description("2026-10"), uris=t("x", "y"))
    spotify.liked = [like("a", 2026, 10)]
    await runner.run("manual")
    assert spotify.playlists[pid].uris == t("x", "y")
    row = (await store.month_rows())["2026-10"]
    assert (row.state, row.created_by_app, row.song_count) == (MonthState.LOCKED, True, 2)


async def test_interrupted_backfill_finishes_on_next_runs(runner, spotify, store):
    spotify.liked = [like("a", 2025, 6), like("b", 2025, 7), like("c", 2025, 8)]
    spotify.crash_after_create = True
    with pytest.raises(SimulatedCrash):
        await runner.run("backfill", backfill=True)
    spotify.crash_after_create = False
    await runner.run("scheduled")  # finishes June (Open, past -> sync, lock)
    (june,) = find(spotify, "June '25")
    assert june.uris == t("a")
    assert (await store.month_rows())["2025-06"].state is MonthState.LOCKED
    assert not find(spotify, "July '25")  # only the backfill creates those
    await runner.run("backfill", backfill=True)  # pressing Create again
    assert [len(find(spotify, n)) for n in ("June '25", "July '25", "August '25")] == [1, 1, 1]


# Deletion, pre-app playlists, warnings


async def test_deleted_playlist_is_marked_and_left_alone(runner, spotify, store):
    spotify.liked = [like("a", 2026, 12)]
    await runner.run("manual")
    (p,) = find(spotify, "December '26")
    spotify.hidden.add(p.id)
    spotify.calls.clear()
    await runner.run("manual")
    assert (await store.month_rows())["2026-12"].state is MonthState.DELETED
    assert (await last_run(store)).summary == "December '26: deleted in Spotify"
    spotify.liked.append(like("b", 2026, 12, 11))
    await runner.run("manual")
    assert spotify.calls == []


async def test_recreate_makes_a_new_playlist(runner, spotify, store):
    spotify.liked = [like("a", 2026, 12)]
    await runner.run("manual")
    (old,) = find(spotify, "December '26")
    spotify.hidden.add(old.id)
    await runner.run("manual")
    assert await runner.recreate("2026-12") is StartResult.STARTED
    await runner.wait()
    new = [p for p in find(spotify, "December '26") if p.id != old.id]
    assert len(new) == 1 and new[0].uris == t("a")
    assert (await store.month_rows())["2026-12"].state is MonthState.OPEN


async def test_deleted_locked_month_is_noticed_and_restored_as_locked(runner, spotify, store):
    spotify.liked = [like("a", 2026, 11), like("b", 2026, 12)]
    await runner.run("backfill", backfill=True)
    (nov,) = find(spotify, "November '26")
    spotify.hidden.add(nov.id)
    await runner.run("manual")
    row = (await store.month_rows())["2026-11"]
    assert row.state is MonthState.DELETED and row.locked_at is not None
    assert "November '26: deleted in Spotify" in (await last_run(store)).summary

    spotify.calls.clear()
    assert await runner.restore("2026-11") == (RestoreResult.RESTORED, None)
    assert not runner.running  # a locked month needs no run
    assert (await store.month_rows())["2026-11"].state is MonthState.LOCKED
    assert nov.id not in spotify.hidden and nov.uris == t("a")
    assert spotify.calls == [("save_to_library", nov.id, None)]  # same playlist, no rewrite
    await runner.run("manual")
    assert (await store.month_rows())["2026-11"].state is MonthState.LOCKED


async def test_restore_open_month_goes_back_to_open_and_syncs(runner, spotify, store):
    spotify.liked = [like("a", 2026, 12)]
    await runner.run("manual")
    (dec,) = find(spotify, "December '26")
    spotify.hidden.add(dec.id)
    await runner.run("manual")
    spotify.liked.append(like("b", 2026, 12, 11))
    assert await runner.restore("2026-12") == (RestoreResult.RESTORED_SYNCING, None)
    await runner.wait()
    assert (await store.month_rows())["2026-12"].state is MonthState.OPEN
    assert find(spotify, "December '26")[0].uris == t("a", "b")


async def test_restore_failure_keeps_the_month_deleted(runner, spotify, store):
    await store.save_month(MonthRow("2026-11", "gone-for-good", MonthState.DELETED, True))
    result, hint = await runner.restore("2026-11")
    assert result is RestoreResult.FAILED and hint is None  # Spotify did not add it back
    spotify.fail["save_to_library"] = 403
    await store.save_month(MonthRow("2026-10", "p", MonthState.DELETED, True))
    result, hint = await runner.restore("2026-10")
    assert result is RestoreResult.FAILED and hint
    rows = await store.month_rows()
    assert rows["2026-11"].state is rows["2026-10"].state is MonthState.DELETED


async def test_restore_refuses_months_that_are_not_deleted(runner, store):
    assert await runner.restore("2026-12") == (RestoreResult.REFUSED, None)
    await store.save_month(MonthRow("2026-11", "p", MonthState.LOCKED, True))
    assert await runner.restore("2026-11") == (RestoreResult.REFUSED, None)
    await store.save_month(MonthRow("2026-10", None, MonthState.DELETED, False))
    assert await runner.restore("2026-10") == (RestoreResult.REFUSED, None)


async def test_recreate_refuses_months_that_are_not_deleted(runner, spotify, store):
    assert await runner.recreate("2026-12") is StartResult.REFUSED
    await store.save_month(MonthRow("2026-11", "p", MonthState.LOCKED, True))
    assert await runner.recreate("2026-11") is StartResult.REFUSED


async def test_old_playlists_are_recorded_and_never_changed(runner, spotify, store):
    old = [spotify.add_playlist(n, uris=t("x")) for n in ("May '25", "April '25")]
    spotify.liked = [like("a", 2025, 5)]
    await runner.run("manual")
    assert spotify.calls == []
    assert [spotify.playlists[p].uris for p in old] == [t("x"), t("x")]
    rows = await store.month_rows()
    assert rows["2025-05"].state is MonthState.LOCKED
    assert not rows["2025-05"].created_by_app
    assert rows["2025-05"].song_count == 1
    assert (await last_run(store)).summary == "2 playlists made before this app recorded"


async def test_duplicate_names_warn_and_write_nothing(runner, spotify, store):
    spotify.add_playlist("December '26")
    spotify.add_playlist("December '26")
    spotify.liked = [like("a", 2026, 12)]
    spotify.skipped_local = 2
    await runner.run("manual")
    assert spotify.calls == []
    assert (await last_run(store)).summary == (
        'Two playlists are named "December \'26". Rename or delete one.; 2 local files skipped'
    )


# Failures


async def test_failed_liked_fetch_writes_nothing(runner, spotify, store):
    spotify.liked = [like("a", 2026, 12)]
    spotify.fail["liked_songs"] = 500
    await runner.run("manual")
    assert spotify.calls == []
    run = await last_run(store)
    assert (run.result, run.error_code) == ("failed", "spotify_down")
    assert run.hint.endswith("The next run will retry.")
    assert await store.liked() == []


async def test_first_error_stops_the_run_and_keeps_earlier_months(runner, spotify, store):
    await store.set_meta("managed_since", "2026-11")
    spotify.liked = [like("a", 2026, 11), like("b", 2026, 12)]
    await runner.run("manual")  # November created and locked, December created
    spotify.liked += [like("c", 2026, 12, 11)]
    spotify.fail["append_items"] = 403
    await runner.run("manual")
    run = await last_run(store)
    assert (run.result, run.error_code) == ("failed", "forbidden")
    assert "Premium" in run.hint
    await runner.run("manual")  # the next run finishes the work
    (dec,) = find(spotify, "December '26")
    assert dec.uris == t("b", "c")


async def test_summary_of_work_done_before_an_error(runner, spotify, store):
    await store.set_meta("managed_since", "2026-11")
    spotify.liked = [like("a", 2026, 11), like("b", 2026, 12)]
    spotify.fail["create_playlist"] = 500
    spotify.fail["my_playlists"] = 500  # fails before anything
    await runner.run("manual")
    assert (await last_run(store)).summary is None
    await runner.run("manual")  # create_playlist fails once, for November
    run = await last_run(store)
    assert run.result == "failed" and run.summary is None
    await runner.run("manual")
    assert (await last_run(store)).result == "ok"


async def test_invalid_grant_sets_reconnect_needed_and_alerts_once(
    runner, spotify, store, accounts, sent
):
    accounts.refresh_error = AuthRevoked("invalid_grant")
    await runner.run("manual")
    assert (await store.get_token()).status == "reconnect_needed"
    run = await last_run(store)
    assert (run.error_code, run.hint) == ("auth_revoked", "Reconnect Spotify.")
    await runner.run("manual")
    assert [title for title, _ in sent.sent] == ["Spotify monthly playlists: reconnect needed"]
    assert accounts.refreshes == 1


async def test_failure_and_recovery_alerts(runner, spotify, sent):
    spotify.fail["liked_songs"] = 500
    await runner.run("manual")
    spotify.fail["liked_songs"] = 500
    await runner.run("manual")  # repeated failure: no new alert
    await runner.run("manual")
    assert [title for title, _ in sent.sent] == [
        "Spotify monthly playlists: run failed",
        "Spotify monthly playlists: working again",
    ]
    assert "unreachable" in sent.sent[0][1]


async def test_unexpected_error_is_recorded(runner, spotify, store):
    async def broken():
        raise KeyError("surprise")

    spotify.liked_songs = broken
    await runner.run("manual")
    run = await last_run(store)
    assert (run.result, run.error_code) == ("failed", "unexpected")
    assert "surprise" in run.error_detail


# Concurrency and preview


async def test_only_one_run_at_a_time(runner, spotify, store):
    spotify.liked = [like("a", 2026, 12)]
    assert runner.start("manual") is StartResult.STARTED
    assert runner.start("manual") is StartResult.ALREADY_RUNNING
    assert await runner.recreate("2026-12") is StartResult.ALREADY_RUNNING
    assert await runner.restore("2026-12") == (RestoreResult.ALREADY_RUNNING, None)
    assert runner.running
    await runner.wait()
    assert not runner.running
    assert len(await store.recent_runs()) == 1


async def test_wait_without_a_run_returns(runner):
    await asyncio.wait_for(runner.wait(), timeout=1)


async def test_preview_reads_only(runner, spotify, store):
    spotify.add_playlist("May '25", uris=t("x"))
    spotify.liked = [like("a", 2025, 5), like("b", 2025, 6), like("c", 2025, 6, 11)]
    assert await runner.preview() == [("2025-06", 2)]
    assert spotify.calls == []
    assert await store.recent_runs() == []
