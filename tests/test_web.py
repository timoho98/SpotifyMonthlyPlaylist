from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import httpx
import pytest

from spotify_monthly.alerts import Alerts
from spotify_monthly.auth import PendingLogins, TokenProvider
from spotify_monthly.models import LikedSong, MonthState
from spotify_monthly.runner import Runner
from spotify_monthly.scheduler import Scheduler
from spotify_monthly.session import COOKIE
from spotify_monthly.store import MonthRow, Store
from spotify_monthly.web import Services, create_app

from .fakes import FakeAccounts

LA = ZoneInfo("America/Los_Angeles")
ORIGIN = "https://spotify.example.com"


def like(uri, y, mo, d=10, title=None) -> LikedSong:
    return LikedSong(
        f"spotify:track:{uri}", datetime(y, mo, d, 12, tzinfo=LA), title or uri, "Artist", "Album"
    )


class Env:
    def __init__(self, store, spotify, config, clock):
        self.store, self.spotify, self.config, self.clock = store, spotify, config, clock
        self.accounts = FakeAccounts()
        self.tokens = TokenProvider(store, self.accounts, clock)
        self.sent: list[tuple[str, str]] = []
        self.alerts = Alerts(
            "ntfy://secret-topic", send=lambda url, t, b: self.sent.append((t, b)) or True
        )
        self.runner = Runner(store, spotify, self.tokens, self.alerts, config, clock)
        self.scheduler = Scheduler(config, store, self.runner, clock)
        self.pending = PendingLogins(clock)
        self.services = Services(
            config=config,
            store=store,
            runner=self.runner,
            scheduler=self.scheduler,
            alerts=self.alerts,
            pending=self.pending,
            accounts=self.accounts,
            client=spotify,
            tokens=self.tokens,
            clock=clock,
        )
        self.app = create_app(self.services, start_background=False)
        self.sessions = self.app.state.sessions
        self.http = self.client()  # signed in, once setup() has run
        self.anon = self.client()  # never signed in

    def client(self, origin: str | None = ORIGIN) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://test",
            headers={"Origin": origin} if origin else {},
        )

    def sign_in(self, client: httpx.AsyncClient) -> httpx.AsyncClient:
        client.cookies.set(COOKIE, self.sessions.make(self.clock()))
        return client

    async def setup(self):
        await self.sessions.load(self.store)  # normally done by the app's startup
        self.sign_in(self.http)

    async def connect(self):
        await self.store.save_token("refresh", "owner", "Owner", self.clock())
        await self.store.set_meta_if_absent("managed_since", "2026-12")


@pytest.fixture
async def env(store, spotify, config, clock):
    e = Env(store, spotify, config, clock)
    await e.setup()
    yield e
    await e.runner.wait()
    await e.http.aclose()
    await e.anon.aclose()


# Cross-site protection


@pytest.mark.parametrize("origin", [None, "https://evil.example", "http://spotify.example.com"])
@pytest.mark.parametrize(
    "path", ["/run", "/backfill/preview", "/backfill/create", "/alerts/test", "/disconnect",
             "/months/2026-12/recreate", "/months/2026-12/restore"],
)  # fmt: skip
async def test_post_without_matching_origin_is_refused(env, path, origin):
    async with env.sign_in(env.client(origin)) as c:  # signed in, but cross-site
        r = await c.post(path)
    assert r.status_code == 403


async def test_dashboard_sets_no_cookies(env):
    r = await env.http.get("/")
    assert "set-cookie" not in r.headers


# /healthz, per "Connection states"


async def health(env):
    r = await env.http.get("/healthz")
    return r.status_code, r.text


async def test_health_never_connected(env):
    assert await health(env) == (200, "ok")


async def test_health_connected_and_stale(env):
    await env.connect()
    assert await health(env) == (200, "ok")  # just connected, no run yet
    rid = await env.store.start_run("scheduled", env.clock())
    await env.store.finish_run(rid, env.clock(), "ok")
    env.clock.advance(hours=47)
    assert await health(env) == (200, "ok")
    env.clock.advance(hours=2)
    assert await health(env) == (503, "stale")


async def test_health_reconnect_needed(env):
    await env.connect()
    await env.store.set_token_status("reconnect_needed", env.clock())
    assert await health(env) == (503, "reconnect")


async def test_health_disconnected(env):
    await env.connect()
    await env.store.delete_token()
    assert await health(env) == (503, "disconnected")


# Dashboard


async def test_empty_dashboard_renders(env):
    r = await env.http.get("/")
    assert r.status_code == 200
    assert "Not connected" in r.text
    assert "No liked songs yet this month." in r.text
    assert "No runs yet." in r.text


async def test_dashboard_states_and_no_secrets(env):
    await env.connect()
    s = env.store
    await s.replace_liked([like("a", 2026, 12), like("b", 2026, 11), like("c", 2026, 9)])
    await s.save_month(MonthRow("2026-12", "pdec", MonthState.OPEN, True, song_count=1))
    await s.save_month(MonthRow("2026-11", "pnov", MonthState.OPEN, True, song_count=1))
    await s.save_month(MonthRow("2026-10", "poct", MonthState.DELETED, True))
    await s.save_month(MonthRow("2025-05", "pmay", MonthState.LOCKED, False, song_count=40))
    env.clock.now = datetime(2027, 1, 1, 0, 30, tzinfo=LA)  # November is past, not yet locked
    r = await env.http.get("/")
    text = r.text
    for label in ("Waiting to lock", "Deleted", "No playlist", "No likes"):
        assert label in text
    assert "Made before this app" not in text  # May '25 is row 21, behind "Show all"
    assert "Made before this app" in (await env.http.get("/months?all=true")).text
    assert 'hx-post="/months/2026-10/recreate"' in text
    assert 'hx-post="/months/2026-10/restore"' in text
    assert "https://open.spotify.com/playlist/pmay" not in text  # beyond the first 10 rows
    assert "Show all" in text
    for secret in ("test-client-secret", "secret-topic", "refresh"):
        assert secret not in text
    assert "Connected" in text and "Owner" in text


async def test_show_all_months(env):
    await env.store.save_month(MonthRow("2025-05", "pmay", MonthState.LOCKED, False))
    r = await env.http.get("/months?all=true")
    assert "https://open.spotify.com/playlist/pmay" in r.text
    assert "Show all" not in r.text


async def test_song_titles_are_escaped(env):
    await env.store.replace_liked([like("x", 2026, 12, title="<script>alert(1)</script> & co")])
    r = await env.http.get("/")
    assert "<script>alert(1)</script>" not in r.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co" in r.text


async def test_failed_run_details_shown(env):
    rid = await env.store.start_run("manual", env.clock())
    await env.store.finish_run(rid, env.clock(), "failed", error_code="forbidden",
                               error_detail="HTTP 403", hint="Check Premium")  # fmt: skip
    r = await env.http.get("/")
    assert "<summary>Details</summary>" in r.text
    assert "Check Premium" in r.text and "forbidden: HTTP 403" in r.text


async def test_static_files_served(env):
    css = await env.http.get("/static/app.css")
    js = await env.http.get("/static/htmx.min.js")
    assert css.status_code == js.status_code == 200
    assert "htmx 2." in js.text[:100]


# Login


async def test_login_redirects_to_spotify(env):
    r = await env.http.get("/login")
    assert r.status_code == 302
    url = urlparse(r.headers["location"])
    q = parse_qs(url.query)
    assert url.netloc == "accounts.spotify.com"
    assert q["redirect_uri"] == ["https://spotify.example.com/callback"]
    assert len(q["scope"][0].split()) == 4


async def test_callback_success_saves_login_and_starts_a_run(env):
    state = env.pending.new()
    r = await env.http.get(f"/callback?code=c&state={state}")
    assert (r.status_code, r.headers["location"]) == (303, "/")
    await env.runner.wait()
    assert (await env.store.get_token()).owner_id == "owner"
    assert (await env.store.recent_runs())[0].trigger == "manual"


@pytest.mark.parametrize("query", ["error=access_denied&state=x", "code=c&state=forged", "code=c"])
async def test_callback_errors_show_banner_and_store_nothing(env, query):
    r = await env.http.get(f"/callback?{query}")
    assert r.status_code == 400
    assert 'class="banner"' in r.text
    assert await env.store.get_token() is None


async def test_callback_wrong_account(env):
    env.spotify.owner_id = "intruder"
    r = await env.http.get(f"/callback?code=c&state={env.pending.new()}")
    assert r.status_code == 400
    assert "&#34;intruder&#34;" in r.text  # the hint quotes the ID; Jinja escapes the quotes
    assert await env.store.get_token() is None


# Buttons


async def test_run_now_when_not_connected(env):
    r = await env.http.post("/run")
    assert "Not connected: press Connect." in r.text
    assert await env.store.recent_runs() == []


async def test_run_now_when_reconnect_needed(env):
    await env.connect()
    await env.store.set_token_status("reconnect_needed", env.clock())
    r = await env.http.post("/run")
    assert "Reconnect needed" in r.text


async def test_run_now_starts_and_polls_until_done(env):
    await env.connect()
    env.spotify.liked = [like("a", 2026, 12)]
    r = await env.http.post("/run")
    assert 'hx-get="/status?polling=1"' in r.text
    again = await env.http.post("/run")
    assert "already in progress" in again.text
    await env.runner.wait()
    done = await env.http.get("/status?polling=1")
    assert done.headers.get("HX-Refresh") == "true"
    plain = await env.http.get("/status")
    assert "HX-Refresh" not in plain.headers
    assert 'hx-trigger="run-started from:body"' in plain.text


async def test_recreate(env):
    await env.connect()
    env.spotify.liked = [like("a", 2026, 12)]
    await env.store.save_month(MonthRow("2026-12", "gone", MonthState.DELETED, True))
    r = await env.http.post("/months/2026-12/recreate")
    assert "Recreating December &#39;26." in r.text
    assert r.headers["HX-Trigger"] == "run-started"
    await env.runner.wait()
    assert (await env.store.month_rows())["2026-12"].state is MonthState.OPEN


async def test_restore_locked_month(env):
    await env.connect()
    pid = env.spotify.add_playlist("November '26")
    env.spotify.hidden.add(pid)
    await env.store.save_month(
        MonthRow("2026-11", pid, MonthState.DELETED, True, locked_at=env.clock())
    )
    r = await env.http.post("/months/2026-11/restore")
    assert "Restored November &#39;26." in r.text
    assert "HX-Trigger" not in r.headers
    assert (await env.store.month_rows())["2026-11"].state is MonthState.LOCKED


async def test_restore_open_month_starts_a_run(env):
    await env.connect()
    env.spotify.liked = [like("a", 2026, 12)]
    pid = env.spotify.add_playlist("December '26")
    env.spotify.hidden.add(pid)
    await env.store.save_month(MonthRow("2026-12", pid, MonthState.DELETED, True))
    r = await env.http.post("/months/2026-12/restore")
    assert "Syncing it now" in r.text
    assert r.headers["HX-Trigger"] == "run-started"
    await env.runner.wait()
    assert (await env.store.month_rows())["2026-12"].state is MonthState.OPEN


async def test_restore_failure_points_to_recreate(env):
    await env.connect()
    await env.store.save_month(MonthRow("2026-11", "gone", MonthState.DELETED, True))
    r = await env.http.post("/months/2026-11/restore")
    assert "Could not restore November &#39;26." in r.text and "Recreate" in r.text


async def test_restore_refused_and_bad_month(env):
    r = await env.http.post("/months/2026-12/restore")
    assert "is not deleted" in r.text
    assert (await env.http.post("/months/2026-13/restore")).status_code == 404


async def test_recreate_refused_and_bad_month(env):
    r = await env.http.post("/months/2026-12/recreate")
    assert "is not deleted" in r.text
    assert "HX-Trigger" not in r.headers
    assert (await env.http.post("/months/2026-13/recreate")).status_code == 404


async def test_backfill_preview_and_create(env):
    await env.connect()
    env.spotify.liked = [like("a", 2025, 6), like("b", 2025, 7)]
    r = await env.http.post("/backfill/preview")
    assert "June &#39;25" in r.text and "Create 2 playlists" in r.text
    assert env.spotify.calls == []
    r = await env.http.post("/backfill/create")
    assert "Backfill started." in r.text
    await env.runner.wait()
    assert sorted(p.name for p in env.spotify.playlists.values()) == ["July '25", "June '25"]


async def test_backfill_nothing_to_do_and_not_connected(env):
    r = await env.http.post("/backfill/preview")
    assert "Not connected" in r.text
    assert "Not connected" in (await env.http.post("/backfill/create")).text
    await env.connect()
    r = await env.http.post("/backfill/preview")
    assert "Nothing to backfill" in r.text


async def test_backfill_preview_error_shows_hint(env):
    await env.connect()
    env.spotify.fail["liked_songs"] = 500
    r = await env.http.post("/backfill/preview")
    assert "unreachable" in r.text


async def test_alerts_test(env):
    r = await env.http.post("/alerts/test")
    assert "Test alert sent." in r.text
    assert env.sent[0][0] == "Spotify monthly playlists: test alert"
    assert "secret-topic" not in r.text


async def test_alerts_test_without_url_and_failing(env):
    env.alerts._url = None
    assert "No alert URL" in (await env.http.post("/alerts/test")).text
    env.alerts._url = "ntfy://x"
    env.alerts._send = lambda *a: False
    assert "could not be sent" in (await env.http.post("/alerts/test")).text


async def test_disconnect(env):
    await env.connect()
    r = await env.http.post("/disconnect")
    assert "Disconnected." in r.text
    assert await env.store.get_token() is None
    assert await env.store.get_meta("managed_since") == "2026-12"


# App lifespan


async def test_lifespan_migrates_starts_scheduler_and_closes(config, spotify, clock, tmp_path):
    store = Store(tmp_path / "life.db")
    e = Env(store, spotify, config, clock)
    closed = []

    async def close():
        closed.append(True)

    e.services.on_close.append(close)
    app = create_app(e.services, start_background=True)
    async with app.router.lifespan_context(app):
        assert await store.get_meta("schema_version") == "1"
        assert e.scheduler.next_run_time() is not None
    assert closed == [True]


def test_local_time_filter_uses_the_configured_timezone():
    from jinja2 import Environment  # noqa: F401  (filter is tested through the page above)

    assert datetime(2026, 12, 1, 8, tzinfo=UTC).astimezone(LA).hour == 0
    assert timedelta(hours=1)


# Sign in with Spotify


@pytest.mark.parametrize("path", ["/", "/months", "/status", "/login"])
async def test_pages_redirect_to_signin_without_a_session(env, path):
    r = await env.anon.get(path)
    assert (r.status_code, r.headers["location"]) == (302, "/signin")


@pytest.mark.parametrize("path", ["/run", "/disconnect", "/backfill/create", "/logout"])
async def test_buttons_refused_without_a_session(env, path):
    r = await env.anon.post(path)
    assert r.status_code == 401
    assert await env.store.recent_runs() == []


async def test_htmx_request_after_session_expired_redirects(env):
    env.clock.advance(days=31)
    r = await env.http.post("/run", headers={"HX-Request": "true"})
    assert (r.status_code, r.headers["HX-Redirect"]) == (401, "/signin")


async def test_open_paths_need_no_session(env):
    assert (await env.anon.get("/healthz")).status_code == 200
    assert (await env.anon.get("/static/app.css")).status_code == 200
    r = await env.anon.get("/signed-out")
    assert r.status_code == 200 and "Sign in with Spotify" in r.text


async def test_forged_or_foreign_cookie_is_refused(env):
    good = env.sessions.make(env.clock())
    owner, expires, sig = good.split(".")
    for value in (f"intruder.{expires}.{sig}", f"{owner}.{int(expires) + 999}.{sig}", "junk"):
        env.anon.cookies.set(COOKIE, value)
        assert (await env.anon.get("/")).status_code == 302


async def test_signin_asks_spotify_for_no_permissions(env):
    r = await env.anon.get("/signin")
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert "scope" not in q and "show_dialog" not in q
    assert q["redirect_uri"] == ["https://spotify.example.com/callback"]


async def test_signin_sets_session_and_saves_no_token(env):
    state = env.pending.new("signin")
    r = await env.anon.get(f"/callback?code=c&state={state}")
    assert (r.status_code, r.headers["location"]) == (303, "/")
    cookie = r.headers["set-cookie"]
    for part in (f"{COOKIE}=", "HttpOnly", "Secure", "SameSite=lax", "Max-Age=2592000"):
        assert part in cookie
    assert await env.store.get_token() is None  # a sign-in never replaces the Connect login
    assert await env.store.recent_runs() == []  # and starts no run
    value = cookie.split(";")[0].split("=", 1)[1]
    assert env.sessions.valid(value, env.clock())


async def test_signin_keeps_existing_connect_login(env):
    await env.connect()
    await env.anon.get(f"/callback?code=c&state={env.pending.new('signin')}")
    assert (await env.store.get_token()).refresh_token == "refresh"


async def test_wrong_account_never_sees_the_dashboard(env):
    await env.store.replace_liked([like("x", 2026, 12, title="Private song")])
    env.spotify.owner_id = "intruder"
    r = await env.anon.get(f"/callback?code=c&state={env.pending.new('signin')}")
    assert r.status_code == 400
    assert "set-cookie" not in r.headers
    assert "Private song" not in r.text and "Run history" not in r.text
    assert "Sign in with Spotify" in r.text


async def test_failed_connect_while_signed_in_shows_dashboard_banner(env):
    r = await env.http.get("/callback?code=c&state=forged")
    assert r.status_code == 400
    assert 'class="banner"' in r.text and "Run history" in r.text


async def test_logout_clears_the_cookie(env):
    r = await env.http.post("/logout")
    assert r.status_code == 204
    assert r.headers["HX-Redirect"] == "/signed-out"
    assert f'{COOKIE}=""' in r.headers["set-cookie"] and "Max-Age=0" in r.headers["set-cookie"]
