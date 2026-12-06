"""Spotify login (Authorization Code flow, confidential client: PKCE is not
needed) and the access-token cache.

The refresh token is the only credential kept on disk. The access token lives
in memory; a restart costs one refresh.
"""

import asyncio
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from .config import Config
from .errors import AuthRevoked, LoginError, NotConnected, WrongAccount
from .months import month_key
from .spotify import AUTHORIZE_URL, SCOPES, SpotifyAccounts, SpotifyClient
from .store import Store

STATE_TTL = timedelta(minutes=10)
REFRESH_MARGIN = timedelta(minutes=5)
Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


SIGNIN = "signin"  # sign in to the page: identity only, no Spotify permissions
CONNECT = "connect"  # give the app playlist access: saves the refresh token


class PendingLogins:
    """`state` values handed to Spotify's login page, each with its purpose.
    Valid for 10 minutes, usable once."""

    def __init__(self, clock: Clock = utc_now):
        self._clock = clock
        self._states: dict[str, tuple[datetime, str]] = {}

    def new(self, purpose: str = CONNECT) -> str:
        now = self._clock()
        self._states = {s: v for s, v in self._states.items() if v[0] > now}
        state = secrets.token_urlsafe(24)
        self._states[state] = (now + STATE_TTL, purpose)
        return state

    def take(self, state: str) -> str | None:
        """The state's purpose, or None if unknown, used or expired."""
        entry = self._states.pop(state, None)
        if entry is None or entry[0] <= self._clock():
            return None
        return entry[1]


def authorize_url(config: Config, pending: PendingLogins, purpose: str = CONNECT) -> str:
    params = {
        "client_id": config.client_id,
        "response_type": "code",
        "redirect_uri": config.redirect_uri,
        "state": pending.new(purpose),
    }
    if purpose == CONNECT:
        params["scope"] = SCOPES
        params["show_dialog"] = "true"  # lets the owner pick the right account
    # A sign-in asks for no scopes: Spotify returns straight away if the browser is
    # already logged in to Spotify and the app was approved before.
    return AUTHORIZE_URL + "?" + urlencode(params)


@dataclass
class _Cached:
    access_token: str
    expires_at: datetime


class TokenProvider:
    """Hands out a valid access token, refreshing it when needed."""

    def __init__(self, store: Store, accounts: SpotifyAccounts, clock: Clock = utc_now):
        self._store = store
        self._accounts = accounts
        self._clock = clock
        self._cached: _Cached | None = None
        self._lock = asyncio.Lock()

    def set(self, access_token: str, expires_in: int) -> None:
        self._cached = _Cached(access_token, self._clock() + timedelta(seconds=expires_in))

    def clear(self) -> None:
        self._cached = None

    async def get(self, force: bool = False) -> str:
        async with self._lock:
            row = await self._store.get_token()
            if row is None:
                self._cached = None
                raise NotConnected("no stored login")
            if row.status == "reconnect_needed":
                self._cached = None
                raise AuthRevoked("login needs reconnecting")
            now = self._clock()
            if (
                not force
                and self._cached is not None
                and self._cached.expires_at - REFRESH_MARGIN > now
            ):
                return self._cached.access_token
            try:
                data = await self._accounts.refresh(row.refresh_token)
            except AuthRevoked:
                self._cached = None
                await self._store.set_token_status("reconnect_needed", self._clock())
                raise
            if data.get("refresh_token") and data["refresh_token"] != row.refresh_token:
                await self._store.update_refresh_token(data["refresh_token"], self._clock())
            self.set(data["access_token"], int(data.get("expires_in", 3600)))
            return self._cached.access_token  # type: ignore[union-attr]


async def handle_callback(
    params: Mapping[str, str],
    *,
    config: Config,
    pending: PendingLogins,
    accounts: SpotifyAccounts,
    client: SpotifyClient,
    store: Store,
    tokens: TokenProvider,
    clock: Clock = utc_now,
) -> str:
    """Finishes a login from Spotify's redirect. Returns its purpose, SIGNIN or
    CONNECT. Raises unless the account is SPOTIFY_OWNER_ID.

    A sign-in only proves who is at the browser: its token has no scopes and is
    thrown away. A connect also saves the refresh token the runs use. Nothing
    is saved unless every check passes."""
    if params.get("error"):
        raise LoginError(f"Spotify returned error={params['error']}")
    state = params.get("state", "")
    purpose = pending.take(state) if state else None
    if purpose is None:
        raise LoginError("unknown or expired login state; start the login again")
    code = params.get("code")
    if not code:
        raise LoginError("Spotify sent no login code")

    data = await accounts.exchange_code(code, config.redirect_uri)
    me = await client.me(access_token=data["access_token"])
    user_id = me.get("id") or ""
    if user_id != config.owner_id:
        raise WrongAccount(got=user_id, expected=config.owner_id)
    if purpose == SIGNIN:
        return SIGNIN

    if not data.get("refresh_token"):
        raise LoginError("Spotify sent no refresh token")
    now = clock()
    display_name = me.get("display_name") or user_id
    await store.save_token(data["refresh_token"], user_id, display_name, now)
    await store.set_meta_if_absent("managed_since", month_key(now, config.tz))
    tokens.set(data["access_token"], int(data.get("expires_in", 3600)))
    return CONNECT
