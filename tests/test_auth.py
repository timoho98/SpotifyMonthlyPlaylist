from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import pytest

from spotify_monthly.auth import PendingLogins, TokenProvider, authorize_url, handle_callback
from spotify_monthly.errors import AuthRevoked, LoginError, NotConnected, WrongAccount
from spotify_monthly.spotify import SCOPES


class FakeAccounts:
    def __init__(self):
        self.refresh_result: dict | Exception = {"access_token": "a1", "expires_in": 3600}
        self.exchange_result: dict = {
            "access_token": "login-access",
            "refresh_token": "login-refresh",
            "expires_in": 3600,
        }
        self.refreshes: list[str] = []
        self.exchanges: list[tuple[str, str]] = []

    async def refresh(self, refresh_token):
        self.refreshes.append(refresh_token)
        if isinstance(self.refresh_result, Exception):
            raise self.refresh_result
        return self.refresh_result

    async def exchange_code(self, code, redirect_uri):
        self.exchanges.append((code, redirect_uri))
        return self.exchange_result


@pytest.fixture
def accounts():
    return FakeAccounts()


@pytest.fixture
def tokens(store, accounts, clock):
    return TokenProvider(store, accounts, clock)


# PendingLogins and authorize_url


def test_state_is_single_use_and_expires(clock):
    pending = PendingLogins(clock)
    s1 = pending.new()
    assert pending.take(s1)
    assert not pending.take(s1)
    s2 = pending.new()
    clock.advance(minutes=11)
    assert not pending.take(s2)
    assert not pending.take("never-issued")


def test_authorize_url_has_scopes_redirect_and_state(config, clock):
    pending = PendingLogins(clock)
    url = urlparse(authorize_url(config, pending))
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "accounts.spotify.com"
    assert q["scope"] == SCOPES
    assert set(SCOPES.split()) == {
        "user-library-read",
        "playlist-read-private",
        "playlist-modify-public",
        "playlist-modify-private",
    }
    assert q["redirect_uri"] == "https://spotify.example.com/callback"
    assert q["client_id"] == "test-client-id"
    assert pending.take(q["state"])


# handle_callback


async def callback(params, *, config, pending, accounts, spotify, store, tokens, clock):
    return await handle_callback(
        params,
        config=config,
        pending=pending,
        accounts=accounts,
        client=spotify,
        store=store,
        tokens=tokens,
        clock=clock,
    )


@pytest.fixture
def login(config, accounts, spotify, store, tokens, clock):
    pending = PendingLogins(clock)

    async def go(params=None, *, state=None):
        if params is None:
            params = {"code": "c", "state": state or pending.new()}
        return await callback(
            params,
            config=config,
            pending=pending,
            accounts=accounts,
            spotify=spotify,
            store=store,
            tokens=tokens,
            clock=clock,
        )

    go.pending = pending
    return go


async def test_first_login_saves_token_and_managed_since(login, store, accounts, tokens):
    assert await login() == "connect"
    row = await store.get_token()
    assert (row.refresh_token, row.owner_id, row.status) == ("login-refresh", "owner", "connected")
    assert await store.get_meta("managed_since") == "2026-12"  # 15 Dec 20:00 UTC = 12:00 LA
    assert accounts.exchanges == [("c", "https://spotify.example.com/callback")]
    assert await tokens.get() == "login-access"  # cached, no refresh needed
    assert accounts.refreshes == []


async def test_later_login_keeps_managed_since(login, store, clock):
    await login()
    clock.advance(days=60)
    await login()
    assert await store.get_meta("managed_since") == "2026-12"


async def test_managed_since_uses_local_month(login, store, clock):
    clock.now = datetime(2027, 1, 1, 7, 30, tzinfo=UTC)  # 23:30 on 31 Dec in LA
    await login()
    assert await store.get_meta("managed_since") == "2026-12"


async def test_wrong_account_rejected_and_nothing_saved(login, spotify, store):
    spotify.owner_id = "someone-else"
    with pytest.raises(WrongAccount) as exc:
        await login()
    assert '"someone-else"' in exc.value.hint
    assert await store.get_token() is None
    assert await store.get_meta("managed_since") is None


async def test_access_denied(login, store):
    with pytest.raises(LoginError, match="access_denied"):
        await login({"error": "access_denied", "state": login.pending.new()})
    assert await store.get_token() is None


@pytest.mark.parametrize("params", [{"code": "c", "state": "forged"}, {"code": "c"}])
async def test_unknown_or_missing_state(login, params, accounts):
    with pytest.raises(LoginError, match="state"):
        await login(params)
    assert accounts.exchanges == []


async def test_expired_state(login, clock, accounts):
    state = login.pending.new()
    clock.advance(minutes=11)
    with pytest.raises(LoginError):
        await login(state=state)


async def test_missing_code(login):
    with pytest.raises(LoginError, match="code"):
        await login({"state": login.pending.new()})


async def test_missing_refresh_token(login, accounts, store):
    accounts.exchange_result = {"access_token": "a", "expires_in": 3600}
    with pytest.raises(LoginError, match="refresh token"):
        await login()
    assert await store.get_token() is None


# TokenProvider


async def test_no_token_row_is_not_connected(tokens):
    with pytest.raises(NotConnected):
        await tokens.get()


async def test_refreshes_when_nothing_cached(tokens, store, accounts, clock):
    await store.save_token("r0", "owner", "Owner", clock())
    assert await tokens.get() == "a1"
    assert accounts.refreshes == ["r0"]
    assert await tokens.get() == "a1"
    assert accounts.refreshes == ["r0"]  # cached


async def test_refresh_five_minutes_before_expiry(tokens, store, accounts, clock):
    await store.save_token("r0", "owner", "Owner", clock())
    await tokens.get()
    clock.advance(minutes=54, seconds=59)
    await tokens.get()
    assert len(accounts.refreshes) == 1
    clock.advance(seconds=2)  # now 4 min 59 s before expiry
    await tokens.get()
    assert len(accounts.refreshes) == 2


async def test_force_refreshes(tokens, store, accounts, clock):
    await store.save_token("r0", "owner", "Owner", clock())
    await tokens.get()
    await tokens.get(force=True)
    assert len(accounts.refreshes) == 2


async def test_new_refresh_token_is_saved(tokens, store, accounts, clock):
    await store.save_token("r0", "owner", "Owner", clock())
    accounts.refresh_result = {"access_token": "a2", "expires_in": 3600, "refresh_token": "r1"}
    await tokens.get()
    assert (await store.get_token()).refresh_token == "r1"


async def test_invalid_grant_sets_reconnect_needed(tokens, store, accounts, clock):
    await store.save_token("r0", "owner", "Owner", clock())
    accounts.refresh_result = AuthRevoked("invalid_grant")
    with pytest.raises(AuthRevoked):
        await tokens.get()
    assert (await store.get_token()).status == "reconnect_needed"
    # Later calls fail without asking Spotify again.
    with pytest.raises(AuthRevoked):
        await tokens.get()
    assert accounts.refreshes == ["r0"]


async def test_clear_forgets_the_cached_token(tokens, store, accounts, clock):
    await store.save_token("r0", "owner", "Owner", clock())
    await tokens.get()
    tokens.clear()
    await tokens.get()
    assert len(accounts.refreshes) == 2


async def test_disconnect_clears_access(tokens, store, clock):
    await store.save_token("r0", "owner", "Owner", clock())
    await tokens.get()
    await store.delete_token()
    with pytest.raises(NotConnected):
        await tokens.get()


def test_clock_default_is_utc():
    from spotify_monthly.auth import utc_now

    assert utc_now().tzinfo is UTC


# Sign-in (page access) versus Connect (playlist access)


def test_state_remembers_its_purpose(clock):
    pending = PendingLogins(clock)
    assert pending.take(pending.new("signin")) == "signin"
    assert pending.take(pending.new()) == "connect"


def test_signin_url_asks_for_no_scopes(config, clock):
    pending = PendingLogins(clock)
    q = {
        k: v[0]
        for k, v in parse_qs(urlparse(authorize_url(config, pending, "signin")).query).items()
    }
    assert "scope" not in q and "show_dialog" not in q
    assert pending.take(q["state"]) == "signin"


async def test_signin_saves_nothing(login, store, tokens, accounts):
    assert await login(state=login.pending.new("signin")) == "signin"
    assert await store.get_token() is None
    assert await store.get_meta("managed_since") is None
    with pytest.raises(NotConnected):
        await tokens.get()


async def test_signin_with_the_wrong_account_is_refused(login, spotify):
    spotify.owner_id = "intruder"
    with pytest.raises(WrongAccount):
        await login(state=login.pending.new("signin"))


async def test_signin_does_not_need_a_refresh_token(login, accounts):
    accounts.exchange_result = {"access_token": "a", "expires_in": 3600}
    assert await login(state=login.pending.new("signin")) == "signin"
