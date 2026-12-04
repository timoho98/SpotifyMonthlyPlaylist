"""SQLite access (/config/app.db).

One connection, guarded by a lock. Every public method is async and runs its
SQL in a worker thread, so the web page and a run never block the event loop.
The default rollback journal is used (no WAL): there is only one connection.
"""

import asyncio
import sqlite3
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import SchemaTooNew
from .models import LikedSong, MonthRecord, MonthState

RUNS_KEPT = 200

# One entry per schema version. Never edit a released step; add a new one.
MIGRATIONS: list[str] = [
    """
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE token (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        refresh_token TEXT NOT NULL,
        owner_id TEXT NOT NULL,
        display_name TEXT,
        status TEXT NOT NULL CHECK (status IN ('connected', 'reconnect_needed')),
        updated_at TEXT NOT NULL
    );
    CREATE TABLE months (
        month TEXT PRIMARY KEY,
        playlist_id TEXT,
        state TEXT NOT NULL CHECK (state IN ('open', 'locked', 'deleted')),
        created_by_app INTEGER NOT NULL,
        song_count INTEGER,
        last_added INTEGER,
        last_removed INTEGER,
        last_synced_at TEXT,
        locked_at TEXT
    );
    CREATE TABLE liked (
        uri TEXT PRIMARY KEY,
        added_at TEXT NOT NULL,
        title TEXT,
        artists TEXT,
        album TEXT
    );
    CREATE TABLE runs (
        id INTEGER PRIMARY KEY,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        trigger TEXT NOT NULL,
        result TEXT CHECK (result IN ('ok', 'failed')),
        summary TEXT,
        error_code TEXT,
        error_detail TEXT,
        hint TEXT
    );
    """,
]
SCHEMA_VERSION = len(MIGRATIONS)


def _ts(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(UTC).isoformat()


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


@dataclass(frozen=True)
class TokenRow:
    refresh_token: str
    owner_id: str
    display_name: str | None
    status: str  # "connected" or "reconnect_needed"
    updated_at: datetime


@dataclass(frozen=True)
class MonthRow:
    month: str
    playlist_id: str | None
    state: MonthState
    created_by_app: bool
    song_count: int | None = None
    last_added: int | None = None
    last_removed: int | None = None
    last_synced_at: datetime | None = None
    locked_at: datetime | None = None

    @property
    def record(self) -> MonthRecord:
        return MonthRecord(self.month, self.playlist_id, self.state, self.created_by_app)


@dataclass(frozen=True)
class RunRow:
    id: int
    started_at: datetime
    finished_at: datetime | None
    trigger: str
    result: str | None  # None while running
    summary: str | None
    error_code: str | None
    error_detail: str | None
    hint: str | None


class Store:
    def __init__(self, path: Path | str):
        path = Path(path)
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()

    def _locked(self, fn: Callable[..., Any], *args: Any) -> Any:
        with self._lock:
            return fn(*args)

    async def _run(self, fn: Callable[..., Any], *args: Any) -> Any:
        return await asyncio.to_thread(self._locked, fn, *args)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # Schema

    async def migrate(self) -> int:
        """Creates or upgrades the schema. Returns the version now in use."""

        def go() -> int:
            c = self._conn
            has_meta = c.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
            ).fetchone()
            version = 0
            if has_meta:
                row = c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
                version = int(row["value"]) if row else 0
            if version > SCHEMA_VERSION:
                raise SchemaTooNew(f"database schema {version}, this app knows {SCHEMA_VERSION}")
            for step in range(version, SCHEMA_VERSION):
                with c:
                    for statement in MIGRATIONS[step].split(";"):
                        if statement.strip():
                            c.execute(statement)
                    c.execute(
                        "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)",
                        (str(step + 1),),
                    )
            return SCHEMA_VERSION

        return await self._run(go)

    # Meta

    async def get_meta(self, key: str) -> str | None:
        def go():
            row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return row["value"] if row else None

        return await self._run(go)

    async def set_meta(self, key: str, value: str) -> None:
        def go():
            with self._conn:
                self._conn.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value)
                )

        await self._run(go)

    async def set_meta_if_absent(self, key: str, value: str) -> bool:
        """Returns True if the value was written."""

        def go():
            with self._conn:
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)", (key, value)
                )
            return cur.rowcount == 1

        return await self._run(go)

    # Token

    async def get_token(self) -> TokenRow | None:
        def go():
            row = self._conn.execute("SELECT * FROM token WHERE id=1").fetchone()
            if not row:
                return None
            return TokenRow(
                row["refresh_token"],
                row["owner_id"],
                row["display_name"],
                row["status"],
                _dt(row["updated_at"]),
            )

        return await self._run(go)

    async def save_token(
        self, refresh_token: str, owner_id: str, display_name: str | None, now: datetime
    ) -> None:
        def go():
            with self._conn:
                self._conn.execute(
                    "INSERT OR REPLACE INTO token "
                    "(id, refresh_token, owner_id, display_name, status, updated_at) "
                    "VALUES (1, ?, ?, ?, 'connected', ?)",
                    (refresh_token, owner_id, display_name, _ts(now)),
                )

        await self._run(go)

    async def update_refresh_token(self, refresh_token: str, now: datetime) -> None:
        def go():
            with self._conn:
                self._conn.execute(
                    "UPDATE token SET refresh_token=?, updated_at=? WHERE id=1",
                    (refresh_token, _ts(now)),
                )

        await self._run(go)

    async def set_token_status(self, status: str, now: datetime) -> None:
        def go():
            with self._conn:
                self._conn.execute(
                    "UPDATE token SET status=?, updated_at=? WHERE id=1", (status, _ts(now))
                )

        await self._run(go)

    async def delete_token(self) -> None:
        def go():
            with self._conn:
                self._conn.execute("DELETE FROM token")

        await self._run(go)

    # Months

    async def month_rows(self) -> dict[str, MonthRow]:
        def go():
            rows = self._conn.execute("SELECT * FROM months ORDER BY month").fetchall()
            return {
                r["month"]: MonthRow(
                    month=r["month"],
                    playlist_id=r["playlist_id"],
                    state=MonthState(r["state"]),
                    created_by_app=bool(r["created_by_app"]),
                    song_count=r["song_count"],
                    last_added=r["last_added"],
                    last_removed=r["last_removed"],
                    last_synced_at=_dt(r["last_synced_at"]),
                    locked_at=_dt(r["locked_at"]),
                )
                for r in rows
            }

        return await self._run(go)

    async def records(self) -> dict[str, MonthRecord]:
        return {k: row.record for k, row in (await self.month_rows()).items()}

    async def save_month(self, row: MonthRow) -> None:
        def go():
            with self._conn:
                self._conn.execute(
                    "INSERT OR REPLACE INTO months (month, playlist_id, state, created_by_app, "
                    "song_count, last_added, last_removed, last_synced_at, locked_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        row.month,
                        row.playlist_id,
                        str(row.state),
                        int(row.created_by_app),
                        row.song_count,
                        row.last_added,
                        row.last_removed,
                        _ts(row.last_synced_at),
                        _ts(row.locked_at),
                    ),
                )

        await self._run(go)

    async def delete_month(self, month: str) -> None:
        def go():
            with self._conn:
                self._conn.execute("DELETE FROM months WHERE month=?", (month,))

        await self._run(go)

    # Liked songs

    async def replace_liked(self, songs: Iterable[LikedSong]) -> None:
        rows = [(s.uri, _ts(s.added_at), s.title, s.artists, s.album) for s in songs]

        def go():
            with self._conn:  # one transaction: readers never see a half-written list
                self._conn.execute("DELETE FROM liked")
                self._conn.executemany(
                    "INSERT OR REPLACE INTO liked (uri, added_at, title, artists, album) "
                    "VALUES (?, ?, ?, ?, ?)",
                    rows,
                )

        await self._run(go)

    async def liked(self, limit: int | None = None) -> list[LikedSong]:
        """Liked songs, newest first."""

        def go():
            sql = "SELECT * FROM liked ORDER BY added_at DESC, uri"
            params: tuple = ()
            if limit is not None:
                sql += " LIMIT ?"
                params = (limit,)
            return [
                LikedSong(r["uri"], _dt(r["added_at"]), r["title"], r["artists"], r["album"])
                for r in self._conn.execute(sql, params)
            ]

        return await self._run(go)

    # Runs

    async def start_run(self, trigger: str, now: datetime) -> int:
        def go():
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO runs (started_at, trigger) VALUES (?, ?)", (_ts(now), trigger)
                )
            return cur.lastrowid

        return await self._run(go)

    async def finish_run(
        self,
        run_id: int,
        now: datetime,
        result: str,
        summary: str | None = None,
        error_code: str | None = None,
        error_detail: str | None = None,
        hint: str | None = None,
    ) -> None:
        def go():
            with self._conn:
                self._conn.execute(
                    "UPDATE runs SET finished_at=?, result=?, summary=?, error_code=?, "
                    "error_detail=?, hint=? WHERE id=?",
                    (_ts(now), result, summary, error_code, error_detail, hint, run_id),
                )
                self._conn.execute(
                    "DELETE FROM runs WHERE id NOT IN "
                    "(SELECT id FROM runs ORDER BY id DESC LIMIT ?)",
                    (RUNS_KEPT,),
                )

        await self._run(go)

    async def close_interrupted_runs(self, now: datetime) -> int:
        """Marks runs left unfinished by a crash or restart as failed. Returns how many."""

        def go():
            with self._conn:
                cur = self._conn.execute(
                    "UPDATE runs SET finished_at=?, result='failed', error_code='interrupted', "
                    "error_detail='The app stopped before this run finished.', "
                    "hint='The app was restarted during this run. The next run finishes "
                    "the work.' WHERE result IS NULL",
                    (_ts(now),),
                )
            return cur.rowcount

        return await self._run(go)

    async def recent_runs(self, limit: int = 30) -> list[RunRow]:
        def go():
            rows = self._conn.execute(
                "SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [_run_row(r) for r in rows]

        return await self._run(go)

    async def last_ok_run(self) -> RunRow | None:
        def go():
            r = self._conn.execute(
                "SELECT * FROM runs WHERE result='ok' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return _run_row(r) if r else None

        return await self._run(go)


def _run_row(r: sqlite3.Row) -> RunRow:
    return RunRow(
        id=r["id"],
        started_at=_dt(r["started_at"]),
        finished_at=_dt(r["finished_at"]),
        trigger=r["trigger"],
        result=r["result"],
        summary=r["summary"],
        error_code=r["error_code"],
        error_detail=r["error_detail"],
        hint=r["hint"],
    )
