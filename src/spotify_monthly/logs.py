"""Logging: plain text to stdout, with " run=<id>" on lines logged inside a run."""

import logging
import sys
from contextvars import ContextVar

# Set by the runner while a run is in progress.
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
    # httpx logs every request URL at INFO; keep that out of normal logs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
