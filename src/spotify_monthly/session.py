"""Page sessions: "Sign in with Spotify", remembered by a signed cookie.

The cookie holds the owner's Spotify ID and an expiry time, signed with
HMAC-SHA256. The signing key is random, made once and kept in app.db, so there
is no setting for it. Changing SPOTIFY_OWNER_ID ends every session.
"""

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from .store import Store

COOKIE = "smp_session"
LIFETIME = timedelta(days=30)
SECRET_KEY = "session_secret"


class Sessions:
    def __init__(self, owner_id: str, secure: bool):
        self._owner_id = owner_id
        self.secure = secure  # send the cookie over HTTPS only
        self._key: bytes | None = None

    async def load(self, store: Store) -> None:
        """Reads the signing key from app.db, creating it on first start."""
        await store.set_meta_if_absent(SECRET_KEY, secrets.token_urlsafe(32))
        self._key = (await store.get_meta(SECRET_KEY)).encode()  # type: ignore[union-attr]

    def _sign(self, payload: str) -> str:
        if self._key is None:
            raise RuntimeError("Sessions.load() was not called")
        mac = hmac.new(self._key, payload.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(mac).decode().rstrip("=")

    def make(self, now: datetime) -> str:
        expires = int((now + LIFETIME).timestamp())
        payload = f"{self._owner_id}.{expires}"
        return f"{payload}.{self._sign(payload)}"

    def valid(self, value: str | None, now: datetime) -> bool:
        if not value or self._key is None:
            return False
        payload, _, signature = value.rpartition(".")
        owner_id, _, expires = payload.rpartition(".")
        if not hmac.compare_digest(signature, self._sign(payload)):
            return False
        if owner_id != self._owner_id or not expires.isdigit():
            return False
        return int(expires) > now.timestamp()

    @property
    def max_age(self) -> int:
        return int(LIFETIME.total_seconds())
