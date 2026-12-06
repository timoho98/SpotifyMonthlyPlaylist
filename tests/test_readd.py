import pytest

from spotify_monthly import readd as readd_module
from spotify_monthly.models import MonthState
from spotify_monthly.readd import readd
from spotify_monthly.store import MonthRow


class FakeLibrary:
    def __init__(self, saved=("p1",), save_works=True):
        self.saved = set(saved)
        self.save_works = save_works
        self.calls: list[tuple[str, str]] = []

    async def in_library(self, pid):
        return pid in self.saved

    async def remove_from_library(self, pid):
        self.calls.append(("remove", pid))
        self.saved.discard(pid)

    async def save_to_library(self, pid):
        self.calls.append(("save", pid))
        if self.save_works:
            self.saved.add(pid)


async def add_month(store, month="2026-12", state=MonthState.OPEN, by_app=True):
    await store.save_month(MonthRow(month, "p1", state, by_app))


async def go(store, lib, month="2026-12"):
    lines: list[str] = []
    ok = await readd(month, store, lib, out=lines.append)
    return ok, " ".join(lines)


async def test_removes_then_adds_back(store):
    await add_month(store)
    lib = FakeLibrary()
    ok, text = await go(store, lib)
    assert ok and lib.calls == [("remove", "p1"), ("save", "p1")]
    assert "December '26" in text and "Recently added" in text


async def test_rerun_after_a_half_finished_try_only_adds_back(store):
    await add_month(store)
    lib = FakeLibrary(saved=())
    ok, _ = await go(store, lib)
    assert ok and lib.calls == [("save", "p1")]


async def test_reports_when_spotify_did_not_add_it_back(store):
    await add_month(store)
    ok, text = await go(store, FakeLibrary(save_works=False))
    assert not ok and "again" in text


async def test_refuses_during_a_run(store, clock):
    await add_month(store)
    await store.start_run("manual", clock())
    lib = FakeLibrary()
    ok, text = await go(store, lib)
    assert not ok and lib.calls == [] and "in progress" in text


@pytest.mark.parametrize(
    "setup",
    [None, {"by_app": False}, {"state": MonthState.DELETED}],
    ids=["unknown", "not-app-made", "deleted"],
)
async def test_refuses_months_it_should_not_touch(store, setup):
    if setup is not None:
        await add_month(store, **setup)
    lib = FakeLibrary()
    ok, _ = await go(store, lib)
    assert not ok and lib.calls == []


def test_main_checks_the_month_argument(capsys):
    assert readd_module.main([]) == 2
    assert readd_module.main(["2026-13"]) == 2
    assert "Usage" in capsys.readouterr().err
