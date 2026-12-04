import os
import sqlite3
import stat
import sys
from datetime import UTC, datetime, timedelta

import pytest

from spotify_monthly.errors import SchemaTooNew
from spotify_monthly.models import LikedSong, MonthState
from spotify_monthly.store import RUNS_KEPT, SCHEMA_VERSION, MonthRow, Store

T0 = datetime(2026, 12, 15, 20, 0, tzinfo=UTC)


async def test_new_file_gets_current_schema(store, config):
    assert await store.get_meta("schema_version") == str(SCHEMA_VERSION)
    assert await store.migrate() == SCHEMA_VERSION  # running again is harmless


async def test_in_memory_store():
    s = Store(":memory:")
    assert await s.migrate() == SCHEMA_VERSION
    s.close()


async def test_newer_schema_refuses_to_start(config):
    s = Store(config.db_path)
    await s.migrate()
    await s.set_meta("schema_version", str(SCHEMA_VERSION + 1))
    s.close()
    s = Store(config.db_path)
    with pytest.raises(SchemaTooNew):
        await s.migrate()
    s.close()


async def test_meta(store):
    assert await store.get_meta("x") is None
    assert await store.set_meta_if_absent("managed_since", "2026-12")
    assert not await store.set_meta_if_absent("managed_since", "2027-01")
    assert await store.get_meta("managed_since") == "2026-12"
    await store.set_meta("managed_since", "2025-01")
    assert await store.get_meta("managed_since") == "2025-01"


async def test_token_lifecycle(store):
    assert await store.get_token() is None
    await store.save_token("r0", "owner", "Owner", T0)
    await store.update_refresh_token("r1", T0)
    await store.set_token_status("reconnect_needed", T0)
    row = await store.get_token()
    assert (row.refresh_token, row.status, row.updated_at) == ("r1", "reconnect_needed", T0)
    await store.save_token("r2", "owner", "Owner", T0)  # reconnect replaces the row
    assert (await store.get_token()).status == "connected"
    await store.delete_token()
    assert await store.get_token() is None


async def test_token_status_is_checked(store):
    await store.save_token("r0", "owner", "Owner", T0)
    with pytest.raises(sqlite3.IntegrityError):
        await store.set_token_status("disconnected", T0)


async def test_months_round_trip(store):
    row = MonthRow(
        "2026-12", "p1", MonthState.OPEN, True, song_count=3, last_added=1, last_removed=0,
        last_synced_at=T0,
    )  # fmt: skip
    await store.save_month(row)
    await store.save_month(MonthRow("2025-05", None, MonthState.LOCKED, False))
    rows = await store.month_rows()
    assert list(rows) == ["2025-05", "2026-12"]
    assert rows["2026-12"] == row
    records = await store.records()
    assert records["2025-05"].playlist_id is None
    assert records["2025-05"].state is MonthState.LOCKED
    await store.delete_month("2026-12")
    assert list(await store.month_rows()) == ["2025-05"]


def song(uri, day):
    return LikedSong(uri, datetime(2026, 12, day, tzinfo=UTC), uri.upper(), "A", "B")


async def test_replace_liked_and_newest_first(store):
    await store.replace_liked([song("a", 1), song("b", 3)])
    await store.replace_liked([song("c", 2), song("d", 5), song("e", 4)])
    assert [s.uri for s in await store.liked()] == ["d", "e", "c"]
    assert [s.uri for s in await store.liked(limit=1)] == ["d"]
    assert (await store.liked())[0].added_at == datetime(2026, 12, 5, tzinfo=UTC)


async def test_naive_timestamps_rejected(store):
    with pytest.raises(ValueError):
        await store.start_run("manual", datetime(2026, 12, 1))


async def test_runs(store):
    rid = await store.start_run("manual", T0)
    assert (await store.recent_runs())[0].result is None  # still running
    assert await store.last_ok_run() is None
    await store.finish_run(rid, T0 + timedelta(seconds=5), "ok", summary="No changes")
    r2 = await store.start_run("scheduled", T0)
    await store.finish_run(
        r2, T0, "failed", error_code="forbidden", error_detail="HTTP 403", hint="Check Premium"
    )
    runs = await store.recent_runs()
    assert [r.id for r in runs] == [r2, rid]
    assert runs[0].hint == "Check Premium"
    last_ok = await store.last_ok_run()
    assert (last_ok.id, last_ok.summary) == (rid, "No changes")


async def test_runs_pruned_to_200(store):
    for _ in range(RUNS_KEPT + 5):
        rid = await store.start_run("manual", T0)
        await store.finish_run(rid, T0, "ok")
    runs = await store.recent_runs(limit=1000)
    assert len(runs) == RUNS_KEPT
    assert runs[0].id == rid


@pytest.mark.skipif(sys.platform == "win32", reason="file modes are POSIX-only")
async def test_database_file_is_private_under_umask_077(tmp_path):
    old = os.umask(0o077)
    try:
        s = Store(tmp_path / "app.db")
        await s.migrate()
        s.close()
    finally:
        os.umask(old)
    assert stat.S_IMODE((tmp_path / "app.db").stat().st_mode) == 0o600
