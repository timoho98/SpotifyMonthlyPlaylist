import pytest

from spotify_monthly.config import load_config
from spotify_monthly.store import Store

from .fakes import FakeClock, FakeSpotify

ENV = {
    "SPOTIFY_CLIENT_ID": "test-client-id",
    "SPOTIFY_CLIENT_SECRET": "test-client-secret",
    "SPOTIFY_OWNER_ID": "owner",
    "BASE_URL": "https://spotify.example.com",
    "TZ": "America/Los_Angeles",
}


@pytest.fixture
def config(tmp_path):
    return load_config(ENV | {"CONFIG_DIR": str(tmp_path / "config")})


@pytest.fixture
async def store(config):
    s = Store(config.db_path)
    await s.migrate()
    yield s
    s.close()


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def spotify():
    return FakeSpotify()
