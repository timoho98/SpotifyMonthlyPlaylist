import io
import logging

import pytest

from spotify_monthly import logs


class Output(io.StringIO):
    def setup(self, level):
        logs.setup_logging(level)
        logging.getLogger().handlers[0].setStream(self)


@pytest.fixture
def output():
    buf = Output()
    yield buf
    for name in ("httpx", "apscheduler"):
        logging.getLogger(name).setLevel(logging.NOTSET)


def test_uvicorn_error_logger_shows_as_uvicorn(output):
    output.setup("INFO")
    logging.getLogger("uvicorn.error").info("Started server process")
    assert " INFO uvicorn Started server process" in output.getvalue()


def test_library_info_lines_hidden_at_info(output):
    output.setup("INFO")
    logging.getLogger("apscheduler.scheduler").info("Adding job tentatively")
    logging.getLogger("httpx").info("HTTP Request: GET")
    logging.getLogger("apscheduler.scheduler").warning("Run time of job was missed")
    text = output.getvalue()
    assert "Adding job" not in text and "HTTP Request" not in text
    assert "was missed" in text


def test_debug_shows_library_lines(output):
    output.setup("DEBUG")
    logging.getLogger("apscheduler.scheduler").info("Adding job tentatively")
    assert "Adding job" in output.getvalue()


def test_run_id_is_appended(output):
    output.setup("INFO")
    token = logs.current_run_id.set(7)
    try:
        logging.getLogger("spotify_monthly.runner").info("Synced")
    finally:
        logs.current_run_id.reset(token)
    assert "spotify_monthly.runner Synced run=7" in output.getvalue()
