"""Optional push alerts through Apprise (off unless APPRISE_URL is set).

Sends only on changes, so a broken login does not alert every day:
- the first failed run after a successful one (or the first run ever, if it fails);
- the login becoming "reconnect needed";
- the first successful run after a failed one.
"""

import asyncio
import logging
from collections.abc import Callable

log = logging.getLogger(__name__)


def _apprise_send(url: str, title: str, body: str) -> bool:
    import apprise  # imported here: slow to import, and unused without a URL

    a = apprise.Apprise()
    if not a.add(url):
        return False
    return bool(a.notify(title=title, body=body))


class Alerts:
    def __init__(
        self, apprise_url: str | None, send: Callable[[str, str, str], bool] = _apprise_send
    ):
        self._url = apprise_url
        self._send = send

    @property
    def configured(self) -> bool:
        return bool(self._url)

    async def notify(self, title: str, body: str) -> bool:
        """Returns True if sent. Never raises: an alert problem must not fail a run."""
        if not self._url:
            return False
        try:
            sent = await asyncio.to_thread(self._send, self._url, title, body)
        except Exception:
            log.exception("Sending the alert failed")
            return False
        if not sent:
            log.warning("Apprise did not send the alert; check APPRISE_URL")
        return sent

    async def on_run_result(
        self,
        *,
        previous_result: str | None,
        result: str,
        became_reconnect_needed: bool,
        detail: str = "",
    ) -> bool:
        if became_reconnect_needed:
            return await self.notify(
                "Spotify monthly playlists: reconnect needed",
                "Spotify no longer accepts the saved login. Open the page and press Connect.",
            )
        if result == "failed" and previous_result != "failed":
            return await self.notify("Spotify monthly playlists: run failed", detail)
        if result == "ok" and previous_result == "failed":
            return await self.notify(
                "Spotify monthly playlists: working again", "The latest run succeeded."
            )
        return False

    async def test(self) -> bool:
        return await self.notify("Spotify monthly playlists: test alert", "Alerts are working.")
