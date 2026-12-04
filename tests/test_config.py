from pathlib import Path

import pytest

from spotify_monthly.config import load_config
from spotify_monthly.errors import ConfigError

GOOD = {
    "SPOTIFY_CLIENT_ID": "cid",
    "SPOTIFY_CLIENT_SECRET": "very-secret",
    "SPOTIFY_OWNER_ID": "owner",
    "BASE_URL": "https://spotify.example.com",
}


def problems(env) -> list[str]:
    with pytest.raises(ConfigError) as exc:
        load_config(env)
    return exc.value.problems


def test_defaults():
    c = load_config(GOOD)
    assert c.tz.key == "America/Los_Angeles"
    assert (c.run_hour, c.run_minute) == (0, 0)
    assert c.apprise_url is None
    assert c.config_dir == Path("/config")
    assert c.db_path == Path("/config/app.db")
    assert c.log_level == "INFO"
    assert c.redirect_uri == "https://spotify.example.com/callback"


def test_all_values_read():
    c = load_config(GOOD | {"TZ": "Europe/London", "RUN_TIME": "23:45",
                            "APPRISE_URL": "ntfy://topic", "CONFIG_DIR": "./config",
                            "LOG_LEVEL": "debug"})  # fmt: skip
    assert c.tz.key == "Europe/London"
    assert (c.run_hour, c.run_minute) == (23, 45)
    assert c.apprise_url == "ntfy://topic"
    assert c.config_dir == Path("./config")
    assert c.log_level == "DEBUG"


def test_secrets_not_in_repr():
    text = repr(load_config(GOOD | {"APPRISE_URL": "ntfy://private-topic"}))
    assert "very-secret" not in text
    assert "private-topic" not in text


def test_all_problems_reported_at_once():
    found = problems({"TZ": "Mars/Base", "RUN_TIME": "24:00", "LOG_LEVEL": "LOUD"})
    assert len(found) == 7  # 4 required + TZ + RUN_TIME + LOG_LEVEL
    assert any("SPOTIFY_CLIENT_ID" in p for p in found)
    assert any("Mars/Base" in p for p in found)
    assert any("24:00" in p for p in found)
    assert any("LOG_LEVEL" in p for p in found)


@pytest.mark.parametrize("value", ["24:00", "7:00", "07:60", "0700", "noon", "07:00:00"])
def test_bad_run_time(value):
    assert any("RUN_TIME" in p for p in problems(GOOD | {"RUN_TIME": value}))


def test_unknown_tz():
    assert any("TZ" in p for p in problems(GOOD | {"TZ": "Pacific/Nowhere"}))


@pytest.mark.parametrize(
    "url",
    ["https://spotify.example.com/", "http://spotify.example.com", "http://localhost:8000",
     "ftp://x"],
)  # fmt: skip
def test_bad_base_url(url):
    assert any("BASE_URL" in p for p in problems(GOOD | {"BASE_URL": url}))


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000", "http://127.0.0.1"])
def test_loopback_base_url_accepted(url):
    assert load_config(GOOD | {"BASE_URL": url}).redirect_uri == f"{url}/callback"


def test_blank_values_count_as_missing():
    found = problems(GOOD | {"SPOTIFY_OWNER_ID": "   "})
    assert found == ["SPOTIFY_OWNER_ID is required"]
