"""Logging: plain text to stdout, with " run=<id>" on lines logged inside a run."""

import logging
import sys
from contextvars import ContextVar

# Set by the runner while a run is in progress.
current_run_id: ContextVar[int | None] = ContextVar("current_run_id", default=None)


# uvicorn's general logger is called "uvicorn.error" even for INFO lines.
_DISPLAY_NAMES = {"uvicorn.error": "uvicorn"}

# Libraries whose INFO lines are noise: httpx logs every request URL, and
# APScheduler logs each job step (the app logs the next run time itself).
_QUIET = ("httpx", "apscheduler")


class _RunIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        run_id = current_run_id.get()
        record.run = f" run={run_id}" if run_id is not None else ""
        record.display_name = _DISPLAY_NAMES.get(record.name, record.name)
        return True


def setup_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(_RunIdFilter())
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(display_name)s %(message)s%(run)s")
    )
    logging.basicConfig(level=level, handlers=[handler], force=True)
    # At DEBUG, show everything; otherwise keep library chatter to warnings.
    quiet = logging.DEBUG if level == "DEBUG" else logging.WARNING
    for name in _QUIET:
        logging.getLogger(name).setLevel(quiet)
