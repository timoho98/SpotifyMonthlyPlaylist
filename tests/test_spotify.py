import json
import logging
from datetime import UTC, datetime

import httpx
import pytest

from spotify_monthly.errors import (
    AuthRevoked,
    Forbidden,
    LoginError,
    NotFound,
    RateLimited,
    SpotifyDown,
    SpotifyError,
)
from spotify_monthly.spotify import API, SpotifyAccounts, SpotifyClient


class FakeTokens:
    def __init__(self):
        self.calls: list[bool] = []

    async def get(self, force: bool = False) -> str:
        self.calls.append(force)
        return "fresh-token" if force else "access-token-SECRET"


class Recorder:
    """httpx MockTransport handler that answers from a queue per (method, path)."""

    def __init__(self):
        self.routes: dict[tuple[str, str], list[httpx.Response]] = {}
        self.requests: list[httpx.Request] = []

    def add(self, method, path, *responses):
        self.routes.setdefault((method, path), []).extend(responses)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.method, request.url.path)
        queue = self.routes.get(key)
        if not queue:
            return httpx.Response(599, text=f"no route for {key}")
        resp = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(resp, Exception):
            raise resp
        return resp


def ok(body) -> httpx.Response:
    return httpx.Response(200, json=body)


@pytest.fixture
def rec():
    return Recorder()


@pytest.fixture
def sleeps():
    return []


@pytest.fixture
def tokens():
    return FakeTokens()


@pytest.fixture
async def client(rec, sleeps, tokens):
    async def sleep(seconds):
        sleeps.append(seconds)

    async with httpx.AsyncClient(transport=httpx.MockTransport(rec)) as http:
        yield SpotifyClient(http, tokens, sleep=sleep)


def path(p: str) -> str:
    return "/v1" + p


# Reads and parsing


def liked_entry(uri, added_at, *, local=False, name="Song"):
    return {
        "added_at": added_at,
        "track": {
            "uri": uri,
            "name": name,
            "is_local": local,
            "artists": [{"name": "A"}, {"name": "B"}],
            "album": {"name": "Album"},
        },
    }


async def test_liked_songs_follows_next_and_skips_local_and_empty(client, rec):
    rec.add(
        "GET",
        path("/me/tracks"),
        ok(
            {
                "items": [liked_entry("spotify:track:1", "2026-12-01T10:00:00Z")],
                "next": f"{API}/me/tracks?offset=50&limit=50",
            }
        ),
        ok(
            {
                "items": [
                    liked_entry("spotify:local:x", "2026-11-01T10:00:00Z", local=True),
                    {"added_at": "2026-10-01T10:00:00Z", "track": None},
                    liked_entry("spotify:track:2", "2026-09-01T10:00:00Z"),
                ],
                "next": None,
            }
        ),
    )
    songs, skipped = await client.liked_songs()
    assert [s.uri for s in songs] == ["spotify:track:1", "spotify:track:2"]
    assert songs[0].added_at == datetime(2026, 12, 1, 10, tzinfo=UTC)
    assert songs[0].artists == "A, B"
    assert songs[0].album == "Album"
    assert skipped == 2
    assert len(rec.requests) == 2


async def test_my_playlists_reads_owner_description_and_items_total(client, rec):
    rec.add(
        "GET",
        path("/me/playlists"),
        ok(
            {
                "items": [
                    {
                        "id": "p1",
                        "name": "December '26",
                        "owner": {"id": "owner"},
                        "description": "x [smp:2026-12]",
                        "items": {"total": 0},
                        "tracks": {"total": 0},
                        "public": True,
                    },
                    None,
                ],
                "next": None,
            }
        ),
    )
    (p,) = await client.my_playlists()
    assert (p.id, p.name, p.owner_id, p.description, p.item_count) == (
        "p1",
        "December '26",
        "owner",
        "x [smp:2026-12]",
        0,
    )


# Shape of a playlist item entry as returned on 2026-12-04 (Phase 0): the song is
# under "item"; "track" is still present as a deprecated duplicate.
PHASE0_ENTRY = {
    "added_at": "2026-12-04T08:56:00Z",
    "added_by": {"id": "owner"},
    "is_local": False,
    "primary_color": None,
    "video_thumbnail": {"url": None},
    "item": {"uri": "spotify:track:1wsUKcolavN2rSXM0lwWid", "type": "track", "name": "S"},
    "track": {"uri": "spotify:track:SHOULD-NOT-BE-READ", "type": "track"},
}


async def test_playlist_items_read_from_item_key(client, rec):
    rec.add(
        "GET",
        path("/playlists/p1/items"),
        ok({"items": [PHASE0_ENTRY, {"item": None, "track": None}], "next": None}),
    )
    assert await client.playlist_item_uris("p1") == ["spotify:track:1wsUKcolavN2rSXM0lwWid"]


async def test_item_count_reads_total(client, rec):
    rec.add("GET", path("/playlists/p1/items"), ok({"items": [PHASE0_ENTRY], "total": 37}))
    assert await client.item_count("p1") == 37
    assert rec.requests[0].url.params["limit"] == "1"


async def test_me(client, rec):
    rec.add("GET", path("/me"), ok({"id": "owner", "display_name": "Tim"}))
    assert (await client.me())["id"] == "owner"


async def test_me_with_explicit_token_does_not_use_provider(client, rec, tokens):
    rec.add("GET", path("/me"), ok({"id": "owner"}))
    await client.me(access_token="login-token")
    assert rec.requests[0].headers["Authorization"] == "Bearer login-token"
    assert tokens.calls == []


# Writes


async def test_create_playlist_sends_no_public_field(client, rec):
    rec.add(
        "POST",
        path("/me/playlists"),
        httpx.Response(201, json={"id": "new", "name": "December '26", "owner": {"id": "owner"}}),
    )
    p = await client.create_playlist("December '26", "desc [smp:2026-12]")
    assert p.id == "new"
    body = json.loads(rec.requests[0].content)
    assert body == {"name": "December '26", "description": "desc [smp:2026-12]"}


async def test_replace_items_250_is_one_put_and_two_posts(client, rec):
    rec.add("PUT", path("/playlists/p1/items"), ok({"snapshot_id": "s"}))
    rec.add("POST", path("/playlists/p1/items"), httpx.Response(201, json={"snapshot_id": "s"}))
    await client.replace_items("p1", [f"spotify:track:{i}" for i in range(250)])
    sent = [(r.method, len(json.loads(r.content)["uris"])) for r in rec.requests]
    assert sent == [("PUT", 100), ("POST", 100), ("POST", 50)]
    assert json.loads(rec.requests[0].content)["uris"][0] == "spotify:track:0"
    assert json.loads(rec.requests[2].content)["uris"][-1] == "spotify:track:249"


async def test_replace_with_nothing_clears_the_playlist(client, rec):
    rec.add("PUT", path("/playlists/p1/items"), ok({"snapshot_id": "s"}))
    await client.replace_items("p1", [])
    assert [(r.method, json.loads(r.content)) for r in rec.requests] == [("PUT", {"uris": []})]


async def test_append_nothing_sends_nothing(client, rec):
    await client.append_items("p1", [])
    assert rec.requests == []


async def test_library_calls_pass_the_playlist_uri_as_a_query(client, rec):
    rec.add("GET", path("/me/library/contains"), ok([True]))
    rec.add("DELETE", path("/me/library"), httpx.Response(200))
    rec.add("PUT", path("/me/library"), httpx.Response(200))
    assert await client.in_library("abc")
    await client.remove_from_library("abc")
    await client.save_to_library("abc")
    assert [(r.method, r.url.params["uris"]) for r in rec.requests] == [
        ("GET", "spotify:playlist:abc"),
        ("DELETE", "spotify:playlist:abc"),
        ("PUT", "spotify:playlist:abc"),
    ]


async def test_in_library_false(client, rec):
    rec.add("GET", path("/me/library/contains"), ok([False]))
    assert not await client.in_library("abc")


async def test_no_request_sends_market(client, rec):
    rec.add("GET", path("/me/tracks"), ok({"items": [], "next": None}))
    rec.add("GET", path("/me/playlists"), ok({"items": [], "next": None}))
    rec.add("GET", path("/playlists/p1/items"), ok({"items": [], "next": None, "total": 0}))
    await client.liked_songs()
    await client.my_playlists()
    await client.playlist_item_uris("p1")
    await client.item_count("p1")
    assert all("market" not in r.url.params for r in rec.requests)


# Retries and errors


async def test_retry_after_2_seconds_is_waited(client, rec, sleeps):
    rec.add(
        "GET",
        path("/me"),
        httpx.Response(429, headers={"Retry-After": "2"}),
        ok({"id": "owner"}),
    )
    assert (await client.me())["id"] == "owner"
    assert sleeps == [2]


async def test_retry_after_300_seconds_raises_at_once(client, rec, sleeps):
    rec.add("GET", path("/me"), httpx.Response(429, headers={"Retry-After": "300"}))
    with pytest.raises(RateLimited):
        await client.me()
    assert sleeps == []


async def test_rate_limit_gives_up_after_three_attempts(client, rec, sleeps):
    rec.add("GET", path("/me"), httpx.Response(429, headers={"Retry-After": "1"}))
    with pytest.raises(RateLimited):
        await client.me()
    assert sleeps == [1, 1]


async def test_bad_retry_after_header_waits_one_second(client, rec, sleeps):
    rec.add(
        "GET", path("/me"), httpx.Response(429, headers={"Retry-After": "soon"}), ok({"id": "o"})
    )
    await client.me()
    assert sleeps == [1]


async def test_5xx_retries_then_spotify_down(client, rec, sleeps):
    rec.add("GET", path("/me"), httpx.Response(502))
    with pytest.raises(SpotifyDown):
        await client.me()
    assert sleeps == [1, 2, 4]


async def test_5xx_then_success(client, rec, sleeps):
    rec.add("GET", path("/me"), httpx.Response(503), ok({"id": "owner"}))
    assert (await client.me())["id"] == "owner"
    assert sleeps == [1]


async def test_network_error_retries_then_spotify_down(client, rec, sleeps):
    rec.add("GET", path("/me"), httpx.ConnectError("boom"))
    with pytest.raises(SpotifyDown):
        await client.me()
    assert sleeps == [1, 2, 4]


async def test_401_then_success_after_one_forced_refresh(client, rec, tokens):
    rec.add("GET", path("/me"), httpx.Response(401), ok({"id": "owner"}))
    assert (await client.me())["id"] == "owner"
    assert tokens.calls == [False, True]
    assert rec.requests[1].headers["Authorization"] == "Bearer fresh-token"


async def test_two_401s_raise_auth_revoked(client, rec, tokens):
    rec.add("GET", path("/me"), httpx.Response(401))
    with pytest.raises(AuthRevoked):
        await client.me()
    assert tokens.calls == [False, True]


@pytest.mark.parametrize(
    ("status", "error"), [(403, Forbidden), (404, NotFound), (400, SpotifyError)]
)
async def test_client_errors(client, rec, status, error):
    rec.add("GET", path("/me"), httpx.Response(status, json={"error": {"message": "nope"}}))
    with pytest.raises(error, match="nope"):
        await client.me()


async def test_logs_and_errors_never_contain_the_token(client, rec, caplog):
    caplog.set_level(logging.DEBUG)
    rec.add("GET", path("/me"), httpx.Response(429, headers={"Retry-After": "1"}))
    with pytest.raises(RateLimited) as exc:
        await client.me()
    assert "SECRET" not in caplog.text
    assert "SECRET" not in str(exc.value)


# Token endpoint


@pytest.fixture
async def accounts(rec, sleeps):
    async def sleep(seconds):
        sleeps.append(seconds)

    async with httpx.AsyncClient(transport=httpx.MockTransport(rec)) as http:
        yield SpotifyAccounts(http, "cid", "csecret", sleep=sleep)


TOKEN = "/api/token"


async def test_exchange_code_sends_form_and_basic_auth(accounts, rec):
    rec.add("POST", TOKEN, ok({"access_token": "a", "refresh_token": "r", "expires_in": 3600}))
    data = await accounts.exchange_code("the-code", "https://x/callback")
    assert data["refresh_token"] == "r"
    req = rec.requests[0]
    assert req.headers["Authorization"].startswith("Basic ")
    form = dict(httpx.QueryParams(req.content.decode()))
    assert form == {
        "grant_type": "authorization_code",
        "code": "the-code",
        "redirect_uri": "https://x/callback",
    }


async def test_refresh_invalid_grant_is_auth_revoked(accounts, rec):
    rec.add("POST", TOKEN, httpx.Response(400, json={"error": "invalid_grant"}))
    with pytest.raises(AuthRevoked):
        await accounts.refresh("old")


async def test_exchange_bad_code_is_login_error(accounts, rec):
    rec.add(
        "POST",
        TOKEN,
        httpx.Response(400, json={"error": "invalid_grant", "error_description": "Invalid code"}),
    )
    with pytest.raises(LoginError, match="Invalid code"):
        await accounts.exchange_code("bad", "https://x/callback")


async def test_invalid_client_is_forbidden(accounts, rec):
    rec.add("POST", TOKEN, httpx.Response(401, json={"error": "invalid_client"}))
    with pytest.raises(Forbidden, match="client ID or secret"):
        await accounts.refresh("r")


async def test_token_endpoint_retries_server_errors(accounts, rec, sleeps):
    rec.add("POST", TOKEN, httpx.Response(500), ok({"access_token": "a"}))
    assert (await accounts.refresh("r"))["access_token"] == "a"
    assert sleeps == [1]


async def test_token_endpoint_down(accounts, rec, sleeps):
    rec.add("POST", TOKEN, httpx.ConnectError("x"))
    with pytest.raises(SpotifyDown):
        await accounts.refresh("r")
    rec.routes.clear()
    rec.add("POST", TOKEN, httpx.Response(502))
    with pytest.raises(SpotifyDown):
        await accounts.refresh("r")


async def test_token_endpoint_non_json_error(accounts, rec):
    rec.add("POST", TOKEN, httpx.Response(400, text="bad"))
    with pytest.raises(AuthRevoked):
        await accounts.refresh("r")
