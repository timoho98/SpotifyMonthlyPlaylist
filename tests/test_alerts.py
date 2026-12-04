import pytest

from spotify_monthly.alerts import Alerts


class Sender:
    def __init__(self, result=True, error=None):
        self.result = result
        self.error = error
        self.sent: list[tuple[str, str, str]] = []

    def __call__(self, url, title, body):
        if self.error:
            raise self.error
        self.sent.append((url, title, body))
        return self.result


async def test_no_url_sends_nothing():
    sender = Sender()
    alerts = Alerts(None, send=sender)
    assert not alerts.configured
    assert not await alerts.test()
    assert sender.sent == []


async def test_test_alert():
    sender = Sender()
    alerts = Alerts("ntfy://topic", send=sender)
    assert alerts.configured
    assert await alerts.test()
    assert sender.sent[0][0] == "ntfy://topic"


@pytest.mark.parametrize(
    ("previous", "result", "reconnect", "expected"),
    [
        ("ok", "failed", False, "run failed"),
        (None, "failed", False, "run failed"),  # the very first run fails
        ("failed", "failed", False, None),  # repeated failures: quiet
        ("failed", "ok", False, "working again"),
        ("ok", "ok", False, None),
        (None, "ok", False, None),
        ("ok", "failed", True, "reconnect needed"),
        ("failed", "failed", True, "reconnect needed"),
    ],
)
async def test_sends_only_on_changes(previous, result, reconnect, expected):
    sender = Sender()
    alerts = Alerts("ntfy://topic", send=sender)
    sent = await alerts.on_run_result(
        previous_result=previous, result=result, became_reconnect_needed=reconnect, detail="d"
    )
    if expected is None:
        assert not sent and sender.sent == []
    else:
        assert sent and expected in sender.sent[0][1]


async def test_send_errors_never_raise(caplog):
    alerts = Alerts("ntfy://topic", send=Sender(error=RuntimeError("network down")))
    assert not await alerts.test()
    assert "Sending the alert failed" in caplog.text


async def test_apprise_refusing_is_logged(caplog):
    alerts = Alerts("ntfy://topic", send=Sender(result=False))
    assert not await alerts.test()
    assert "APPRISE_URL" in caplog.text


def test_real_apprise_rejects_a_bad_url():
    from spotify_monthly.alerts import _apprise_send

    assert _apprise_send("not-a-valid-url", "t", "b") is False
