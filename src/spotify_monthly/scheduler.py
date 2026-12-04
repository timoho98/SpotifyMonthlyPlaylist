"""Daily run at RUN_TIME in TZ, plus a catch-up run at startup."""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from .config import Config
from .runner import Runner, StartResult
from .store import Store

log = logging.getLogger(__name__)
Clock = Callable[[], datetime]
JOB_ID = "daily-sync"
STARTUP_IF_OLDER_THAN = timedelta(hours=24)


class Scheduler:
    def __init__(self, config: Config, store: Store, runner: Runner, clock: Clock):
        self._config = config
        self._store = store
        self._runner = runner
        self._clock = clock
        self._scheduler: AsyncIOScheduler | None = None

    def trigger(self) -> CronTrigger:
        return CronTrigger(
            hour=self._config.run_hour, minute=self._config.run_minute, timezone=self._config.tz
        )

    async def _connected(self) -> bool:
        token = await self._store.get_token()
        return token is not None and token.status == "connected"

    async def scheduled_run(self) -> StartResult | None:
        """The daily job. Does nothing (and records nothing) unless connected."""
        if not await self._connected():
            log.info("Scheduled run skipped: not connected")
            return None
        return self._runner.start("scheduled")

    async def startup(self) -> StartResult | None:
        """Closes runs a restart interrupted, then runs now if connected and the
        last successful run is over 24 hours old (or there is none)."""
        closed = await self._store.close_interrupted_runs(self._clock())
        if closed:
            log.warning("Marked %d interrupted run(s) as failed", closed)
        if not await self._connected():
            return None
        last_ok = await self._store.last_ok_run()
        if last_ok is not None and self._clock() - last_ok.started_at < STARTUP_IF_OLDER_THAN:
            return None
        return self._runner.start("startup")

    async def start(self) -> None:
        """Starts the daily job (needs a running event loop) and the startup check."""
        self._scheduler = AsyncIOScheduler(timezone=self._config.tz)
        self._scheduler.add_job(
            self.scheduled_run,
            self.trigger(),
            id=JOB_ID,
            misfire_grace_time=3600,
            coalesce=True,
            max_instances=1,
        )
        self._scheduler.start()
        log.info("Next scheduled run: %s", self.next_run_time())
        await self.startup()

    def shutdown(self) -> None:
        if self._scheduler is not None and self._scheduler.running:
            self._scheduler.shutdown(wait=False)

    def next_run_time(self) -> datetime | None:
        if self._scheduler is None:
            return None
        job = self._scheduler.get_job(JOB_ID)
        return job.next_run_time if job else None
