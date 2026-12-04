"""Container settings, read once from environment variables at startup."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import ConfigError

REQUIRED = ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "SPOTIFY_OWNER_ID", "BASE_URL")
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
_RUN_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_LOOPBACK = re.compile(r"^http://127\.0\.0\.1(:\d{1,5})?(/.*)?$")


@dataclass(frozen=True)
class Config:
    client_id: str
    client_secret: str = field(repr=False)
    owner_id: str
    base_url: str
    tz: ZoneInfo
    run_hour: int
    run_minute: int
    apprise_url: str | None = field(repr=False)
    config_dir: Path
    log_level: str

    @property
    def redirect_uri(self) -> str:
        return f"{self.base_url}/callback"

    @property
    def db_path(self) -> Path:
        return self.config_dir / "app.db"


def load_config(environ: Mapping[str, str]) -> Config:
    """Builds a Config, or raises one ConfigError listing every problem found."""

    def get(name: str, default: str = "") -> str:
        return (environ.get(name) or default).strip()

    problems = [f"{name} is required" for name in REQUIRED if not get(name)]

    tz_name = get("TZ", "America/Los_Angeles")
    tz = None
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        problems.append(f'TZ "{tz_name}" is not a known timezone (example: America/Los_Angeles)')

    run_time = get("RUN_TIME", "00:00")
    match = _RUN_TIME.match(run_time)
    if not match:
        problems.append(f'RUN_TIME "{run_time}" must be HH:MM in 24-hour time (example: 00:00)')

    base_url = get("BASE_URL")
    if base_url:
        if base_url.endswith("/"):
            problems.append("BASE_URL must not end with a slash")
        if not (base_url.startswith("https://") or _LOOPBACK.match(base_url)):
            problems.append(
                "BASE_URL must start with https:// (or http://127.0.0.1 for local runs); "
                "Spotify rejects other redirect addresses"
            )

    log_level = get("LOG_LEVEL", "INFO").upper()
    if log_level not in LOG_LEVELS:
        problems.append(f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}")

    if problems:
        raise ConfigError(problems)

    assert tz is not None and match is not None
    return Config(
        client_id=get("SPOTIFY_CLIENT_ID"),
        client_secret=get("SPOTIFY_CLIENT_SECRET"),
        owner_id=get("SPOTIFY_OWNER_ID"),
        base_url=base_url,
        tz=tz,
        run_hour=int(match.group(1)),
        run_minute=int(match.group(2)),
        apprise_url=get("APPRISE_URL") or None,
        config_dir=Path(get("CONFIG_DIR", "/config")),
        log_level=log_level,
    )
