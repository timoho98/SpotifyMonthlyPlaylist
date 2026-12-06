from datetime import UTC, datetime, timedelta

import pytest

from spotify_monthly.session import LIFETIME, Sessions

NOW = datetime(2026, 12, 5, tzinfo=UTC)


@pytest.fixture
async def sessions(store):
    s = Sessions("owner", secure=True)
    await s.load(store)
    return s


async def test_valid_until_it_expires(sessions):
    value = sessions.make(NOW)
    assert sessions.valid(value, NOW)
    assert sessions.valid(value, NOW + LIFETIME - timedelta(seconds=1))
    assert not sessions.valid(value, NOW + LIFETIME)


async def test_tampering_is_detected(sessions):
    owner, expires, sig = sessions.make(NOW).split(".")
    assert not sessions.valid(f"other.{expires}.{sig}", NOW)
    assert not sessions.valid(f"{owner}.{int(expires) + 1}.{sig}", NOW)
    assert not sessions.valid(f"{owner}.{expires}.{sig[:-1]}x", NOW)
    for junk in (None, "", "a.b", "...", "owner.notanumber.sig"):
        assert not sessions.valid(junk, NOW)


async def test_key_survives_restarts_and_owner_change_ends_sessions(store):
    first = Sessions("owner", secure=True)
    await first.load(store)
    value = first.make(NOW)
    again = Sessions("owner", secure=True)
    await again.load(store)  # same key from app.db
    assert again.valid(value, NOW)
    other_owner = Sessions("someone", secure=True)
    await other_owner.load(store)
    assert not other_owner.valid(value, NOW)


def test_unloaded_sessions_refuse_everything():
    s = Sessions("owner", secure=False)
    assert not s.valid("owner.9999999999.sig", NOW)
    with pytest.raises(RuntimeError):
        s.make(NOW)
    assert s.max_age == 30 * 24 * 3600
