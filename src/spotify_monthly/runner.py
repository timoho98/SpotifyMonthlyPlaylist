"""Carries out one sync run: fetch, plan, apply (design doc, "One run, step by step").

Only one run at a time. The first Spotify error stops the run; months already
applied stay as they are, and the next run handles the rest. Nothing is written
to Spotify unless the full Liked Songs fetch succeeded.
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from . import engine
from .alerts import Alerts
from .config import Config
from .errors import AppError, code_for, hint_for
from .logs import current_run_id
from .models import (
    Adopt,
    Create,
    LikedSong,
    Lock,
    MarkDeleted,
    MonthState,
    Playlist,
    RecordPreApp,
    Sync,
    Warn,
)
from .months import description, month_name, parse_marker
from .store import MonthRow, Store

log = logging.getLogger(__name__)
Clock = Callable[[], datetime]


class Spotify(Protocol):
    async def liked_songs(self) -> tuple[list[LikedSong], int]: ...
    async def my_playlists(self) -> list[Playlist]: ...
    async def item_count(self, playlist_id: str) -> int: ...
    async def playlist_item_uris(self, playlist_id: str) -> list[str]: ...
    async def create_playlist(self, name: str, description: str) -> Playlist: ...
    async def replace_items(self, playlist_id: str, uris: list[str]) -> None: ...
    async def append_items(self, playlist_id: str, uris: list[str]) -> None: ...
    async def save_to_library(self, playlist_id: str) -> None: ...
    async def in_library(self, playlist_id: str) -> bool: ...


class TokenSource(Protocol):
    async def get(self, force: bool = False) -> str: ...


class StartResult(StrEnum):
    STARTED = "started"
    ALREADY_RUNNING = "already_running"
    REFUSED = "refused"


class RestoreResult(StrEnum):
    RESTORED = "restored"  # back to Locked; nothing to sync
    RESTORED_SYNCING = "restored_syncing"  # back to Open; a run was started
    ALREADY_RUNNING = "already_running"
    REFUSED = "refused"  # not a Deleted month with a playlist ID
    FAILED = "failed"  # Spotify refused or did not add it back: try Recreate


@dataclass
class _Summary:
    months: dict[str, list[str]] = field(default_factory=dict)
    pre_app: int = 0
    warnings: list[str] = field(default_factory=list)
    skipped_local: int = 0

    def add(self, month: str, part: str) -> None:
        self.months.setdefault(month, []).append(part)

    def text(self) -> str:
        parts = [f"{month_name(m)}: {', '.join(p)}" for m, p in self.months.items()]
        if self.pre_app:
            parts.append(f"{self.pre_app} playlists made before this app recorded")
        parts += self.warnings
        if self.skipped_local:
            parts.append(f"{self.skipped_local} local files skipped")
        return "; ".join(parts) if parts else "No changes"


class Runner:
    def __init__(
        self,
        store: Store,
        client: Spotify,
        tokens: TokenSource,
        alerts: Alerts,
        config: Config,
        clock: Clock,
    ):
        self._store = store
        self._client = client
        self._tokens = tokens
        self._alerts = alerts
        self._config = config
        self._clock = clock
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self._lock.locked() or (self._task is not None and not self._task.done())

    def start(self, trigger: str, backfill: bool = False) -> StartResult:
        """Starts a run in the background, unless one is already running."""
        if self.running:
            return StartResult.ALREADY_RUNNING
        self._task = asyncio.create_task(self.run(trigger, backfill))
        return StartResult.STARTED

    async def wait(self) -> None:
        """Waits for the background run, if any (used by tests and shutdown)."""
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)

    async def recreate(self, month: str) -> StartResult:
        """Removes a Deleted month's record and starts a run, which creates it again
        (or, for a month before managed_since, lists it in the backfill preview)."""
        if self.running:
            return StartResult.ALREADY_RUNNING
        row = (await self._store.month_rows()).get(month)
        if row is None or row.state != MonthState.DELETED:
            return StartResult.REFUSED
        await self._store.delete_month(month)
        return self.start("manual")

    async def restore(self, month: str) -> tuple[RestoreResult, str | None]:
        """Adds a Deleted month's playlist back to the library by ID (same playlist,
        same songs). A month that had been locked goes back to Locked; any other
        goes back to Open and a run starts to sync it. Returns the result and, on
        FAILED, a hint."""
        if self.running:
            return RestoreResult.ALREADY_RUNNING, None
        async with self._lock:  # no run may start (and re-mark it) halfway through
            row = (await self._store.month_rows()).get(month)
            if row is None or row.state != MonthState.DELETED or row.playlist_id is None:
                return RestoreResult.REFUSED, None
            try:
                await self._tokens.get()
                await self._client.save_to_library(row.playlist_id)
                back = await self._client.in_library(row.playlist_id)
            except AppError as e:
                log.warning("Restore of %s failed: %s (%s)", month, code_for(e), e)
                return RestoreResult.FAILED, hint_for(e)
            if not back:
                log.warning("Restore of %s: Spotify did not add the playlist back", month)
                return RestoreResult.FAILED, None
            state = MonthState.LOCKED if row.locked_at is not None else MonthState.OPEN
            await self._store.save_month(replace(row, state=state))
            log.info("Restored %s (%s)", month_name(month), state)
        if state == MonthState.OPEN:
            self.start("manual")
            return RestoreResult.RESTORED_SYNCING, None
        return RestoreResult.RESTORED, None

    async def preview(self) -> list[tuple[str, int]]:
        """Backfill preview: the months a backfill would create, with song counts.
        Reads from Spotify (current likes and playlists); writes nothing anywhere."""
        await self._tokens.get()
        liked, _ = await self._client.liked_songs()
        playlists = await self._client.my_playlists()
        records = await self._store.records()
        counts = {
            pid: await self._client.item_count(pid)
            for pid in engine.needs_item_count(records, playlists, self._config.owner_id)
        }
        return engine.preview(
            liked=liked,
            records=records,
            playlists=playlists,
            playlists_complete=True,
            item_counts=counts,
            owner_id=self._config.owner_id,
            tz=self._config.tz,
            now=self._clock(),
            managed_since=await self._store.get_meta("managed_since"),
        )

    async def run(self, trigger: str, backfill: bool = False) -> None:
        async with self._lock:
            previous = await self._store.recent_runs(limit=1)
            previous_result = previous[0].result if previous else None
            token_before = await self._store.get_token()
            run_id = await self._store.start_run(trigger, self._clock())
            reset = current_run_id.set(run_id)
            summary = _Summary()
            try:
                log.info("Run started (%s%s)", trigger, ", backfill" if backfill else "")
                await self._sync(summary, backfill)
            except AppError as e:
                await self._finish_failed(run_id, summary, e)
            except Exception as e:  # a bug: record it rather than lose it
                log.exception("Run failed with an unexpected error")
                await self._finish_failed(run_id, summary, e)
            else:
                await self._store.finish_run(run_id, self._clock(), "ok", summary.text())
                log.info("Run finished: %s", summary.text())
            finally:
                current_run_id.reset(reset)

            run = (await self._store.recent_runs(limit=1))[0]
            token_after = await self._store.get_token()
            became_reconnect = (
                token_before is not None
                and token_before.status != "reconnect_needed"
                and token_after is not None
                and token_after.status == "reconnect_needed"
            )
            await self._alerts.on_run_result(
                previous_result=previous_result,
                result=run.result or "failed",
                became_reconnect_needed=became_reconnect,
                detail=f"{run.hint or ''}\n{run.error_detail or ''}".strip(),
            )

    async def _finish_failed(self, run_id: int, summary: _Summary, error: Exception) -> None:
        done = summary.text()
        await self._store.finish_run(
            run_id,
            self._clock(),
            "failed",
            summary=None if done == "No changes" else f"Done before the error: {done}",
            error_code=code_for(error),
            error_detail=str(error) or type(error).__name__,
            hint=hint_for(error),
        )
        log.warning("Run failed: %s (%s)", code_for(error), error)

    async def _sync(self, summary: _Summary, backfill: bool) -> None:
        now = self._clock()
        await self._tokens.get()  # fails early on a revoked login

        liked, skipped = await self._client.liked_songs()
        summary.skipped_local = skipped
        await self._store.replace_liked(liked)

        playlists = await self._client.my_playlists()
        by_id = {p.id: p for p in playlists}
        rows = await self._store.month_rows()
        records = {k: r.record for k, r in rows.items()}
        counts = {
            pid: await self._client.item_count(pid)
            for pid in engine.needs_item_count(records, playlists, self._config.owner_id)
        }
        plans = engine.plan(
            liked=liked,
            records=records,
            playlists=playlists,
            playlists_complete=True,  # my_playlists() raises rather than return part of the list
            item_counts=counts,
            owner_id=self._config.owner_id,
            tz=self._config.tz,
            now=now,
            managed_since=await self._store.get_meta("managed_since"),
            backfill=backfill,
        )
        for month_plan in plans:
            await self._apply(month_plan, rows.get(month_plan.month), by_id, counts, summary)

    async def _apply(
        self,
        month_plan: engine.MonthPlan,
        row: MonthRow | None,
        by_id: dict[str, Playlist],
        counts: dict[str, int],
        summary: _Summary,
    ) -> None:
        month = month_plan.month
        for action in month_plan.actions:
            now = self._clock()
            match action:
                case Create():
                    p = await self._client.create_playlist(month_name(month), description(month))
                    # Saved before filling, so a crash now is recovered by rules 6-7.
                    row = MonthRow(month, p.id, MonthState.OPEN, created_by_app=True)
                    await self._store.save_month(row)
                    summary.add(month, "created")
                case Adopt(playlist_id=pid, locked=locked):
                    made_by_app = (
                        parse_marker((by_id.get(pid) or _NO_PLAYLIST).description) == month
                    )
                    row = MonthRow(
                        month,
                        pid,
                        MonthState.LOCKED if locked else MonthState.OPEN,
                        created_by_app=made_by_app,
                        song_count=counts.get(pid) if locked else None,
                        locked_at=now if locked else None,
                    )
                    await self._store.save_month(row)
                    summary.add(month, "adopted, locked" if locked else "adopted")
                case Sync(uris=desired):
                    assert row is not None and row.playlist_id is not None
                    added, removed = await self._write_songs(row.playlist_id, list(desired))
                    row = replace(
                        row,
                        song_count=len(desired),
                        last_added=added,
                        last_removed=removed,
                        last_synced_at=now,
                    )
                    await self._store.save_month(row)
                    if added or removed:
                        summary.add(month, f"+{added} / -{removed}")
                case Lock():
                    assert row is not None
                    row = replace(row, state=MonthState.LOCKED, locked_at=now)
                    await self._store.save_month(row)
                    summary.add(month, "locked")
                case MarkDeleted():
                    assert row is not None
                    row = replace(row, state=MonthState.DELETED)
                    await self._store.save_month(row)
                    summary.add(month, "deleted in Spotify")
                case RecordPreApp(playlist_id=pid):
                    count = by_id[pid].item_count if pid is not None else None
                    row = MonthRow(
                        month, pid, MonthState.LOCKED, False, song_count=count, locked_at=now
                    )
                    await self._store.save_month(row)
                    summary.pre_app += 1
                case Warn(message=message):
                    summary.warnings.append(message)
                    log.warning("%s", message)
                case _:  # pragma: no cover  (every action type is handled above)
                    raise AssertionError(f"unknown action {action!r}")

    async def _write_songs(self, playlist_id: str, desired: list[str]) -> tuple[int, int]:
        """Makes the playlist equal `desired`, writing as little as possible.
        Returns (songs added, songs removed)."""
        current = await self._client.playlist_item_uris(playlist_id)
        if current == desired:
            return 0, 0
        if desired[: len(current)] == current:
            await self._client.append_items(playlist_id, desired[len(current) :])
        else:
            await self._client.replace_items(playlist_id, desired)
        added = len(set(desired) - set(current))
        removed = len(set(current) - set(desired))
        return added, removed


_NO_PLAYLIST = Playlist("", "", "", None, None)
