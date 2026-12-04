"""Entry point: python -m spotify_monthly

Phase 1 only loads the settings and sets up logging. The store, Spotify
client, runner, scheduler and web app are wired in here in later phases.
"""

import logging
import os
import sys
from contextvars import ContextVar

from .config import load_config
from .errors import ConfigError

# Set by the runner while a run is in progress, so its log lines carry the run ID.
current_run_id: ContextVar[int | None] = ContextVar("current_run_id", default=None)


class _RunIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        run_id = current_run_id.get()
        record.run = f" run={run_id}" if run_id is not None else ""
        return True


def setup_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(_RunIdFilter())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s%(run)s"))
    logging.basicConfig(level=level, handlers=[handler], force=True)


def main() -> int:
    try:
        config = load_config(os.environ)
    except ConfigError as e:
        print("Settings problem:", *e.problems, sep="\n  - ", file=sys.stderr)
        return 1
    setup_logging(config.log_level)
    logging.getLogger("spotify_monthly").info(
        "Settings loaded: owner=%s tz=%s run_time=%02d:%02d base_url=%s",
        config.owner_id, config.tz.key, config.run_hour, config.run_minute, config.base_url,
    )  # fmt: skip
    logging.getLogger("spotify_monthly").warning("The app itself is not built yet (Phase 1).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
