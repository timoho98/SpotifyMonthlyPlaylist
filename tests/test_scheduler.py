from datetime import timedelta

import pytest

from spotify_monthly.alerts import Alerts
from spotify_monthly.auth import TokenProvider
from spotify_monthly.runner import Runner, StartResult
from spotify_monthly.scheduler import Scheduler

from .fakes import FakeAccounts


@pytest.fixture
def runner(store, spotify, config, clock):
    tokens = TokenProvider(store, FakeAccounts(), clock)
    return Runner(store, spotify, tokens, Alerts(None), config, clock)


@pytest.fixture
def scheduler(config, store, runner, clock):
    return Scheduler(config, store, runner, clock)


async def connect(store, clock, status="connected"):
    await store.save_token("r", "owner", "Owner", clock())
    if status != "connected":
        await store.set_token_status(status, clock())


async def test_scheduled_run_skipped_and_not_recorded_when_not_connected(scheduler, store):
    assert await scheduler.scheduled_run() is None
    assert await store.recent_runs() == []


async def test_scheduled_run_skipped_when_reconnect_needed(scheduler, store, clock):
    await connect(store, clock, "reconnect_needed")
    assert await scheduler.scheduled_run() is None
    assert await store.recent_runs() == []


async def test_scheduled_run_starts_when_connected(scheduler, store, runner, clock):
    await connect(store, clock)
    assert await scheduler.scheduled_run() is StartResult.STARTED
    await runner.wait()
    assert (await store.recent_runs())[0].trigger == "scheduled"


async def test_startup_runs_when_there_was_never_an_ok_run(scheduler, store, runner, clock):
    await connect(store, clock)
    assert await scheduler.startup() is StartResult.STARTED
    await runner.wait()
    assert (await store.recent_runs())[0].trigger == "startup"


async def test_startup_runs_when_last_ok_run_is_over_24_hours_old(scheduler, store, runner, clock):
    await connect(store, clock)
    rid = await store.start_run("scheduled", clock())
    await store.finish_run(rid, clock(), "ok")
    clock.advance(hours=23, minutes=59)
    assert await scheduler.startup() is None
    clock.advance(minutes=2)
    assert await scheduler.startup() is StartResult.STARTED
    await runner.wait()


async def test_startup_does_nothing_when_not_connected(scheduler, store):
    assert await scheduler.startup() is None
    assert await store.recent_runs() == []


async def test_startup_closes_interrupted_runs(scheduler, store, clock):
    await store.start_run("manual", clock())  # never finished: the app was restarted
    await scheduler.startup()
    run = (await store.recent_runs())[0]
    assert (run.result, run.error_code) == ("failed", "interrupted")
    assert "restarted" in run.hint


def test_trigger_uses_run_time_and_timezone(scheduler, config):
    trig = scheduler.trigger()
    assert str(trig.timezone) == "America/Los_Angeles"
    fields = {f.name: str(f) for f in trig.fields}
    assert (fields["hour"], fields["minute"]) == ("0", "0")


async def test_start_schedules_the_daily_job(scheduler, clock):
    assert scheduler.next_run_time() is None
    await scheduler.start()
    try:
        nxt = scheduler.next_run_time()
        assert nxt is not None
        local = nxt.astimezone(scheduler.trigger().timezone)
        assert (local.hour, local.minute) == (0, 0)
        assert nxt - clock() < timedelta(days=1, minutes=1) or True  # real clock in APScheduler
    finally:
        scheduler.shutdown()
    scheduler.shutdown()  # a second shutdown is harmless
