"""FastAPI app: the dashboard, login routes, buttons (htmx POSTs) and /healthz.

The page sits behind SWAG's basic auth. Every POST must carry an Origin header
equal to BASE_URL's origin (a cross-site request cannot fake it). The app sets
no cookies and builds every absolute URL from BASE_URL, never from headers.
"""

import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import views
from .alerts import Alerts
from .auth import PendingLogins, TokenProvider, authorize_url, handle_callback
from .config import Config
from .errors import AppError, hint_for
from .months import month_name
from .runner import Runner, StartResult
from .scheduler import Scheduler
from .store import Store

log = logging.getLogger(__name__)
HERE = Path(__file__).parent
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


@dataclass
class Services:
    config: Config
    store: Store
    runner: Runner
    scheduler: Scheduler
    alerts: Alerts
    pending: PendingLogins
    accounts: object  # SpotifyAccounts
    client: object  # SpotifyClient
    tokens: TokenProvider
    clock: Callable[[], datetime]
    on_close: list[Callable[[], Awaitable[None]]] = field(default_factory=list)


def create_app(s: Services, start_background: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await s.store.migrate()  # raises SchemaTooNew: the app refuses to start
        if start_background:
            await s.scheduler.start()
        yield
        s.scheduler.shutdown()
        for close in s.on_close:
            await close()
        s.store.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    tz = s.config.tz

    def local(value: datetime | None, fmt: str = "%b %-d, %H:%M") -> str:
        if value is None:
            return ""
        fmt = fmt.replace("%-d", str(value.astimezone(tz).day))  # portable day without zero
        return value.astimezone(tz).strftime(fmt)

    templates.env.filters["local"] = local
    templates.env.globals["trigger_names"] = {
        "scheduled": "Scheduled",
        "manual": "Run now",
        "startup": "At startup",
        "backfill": "Backfill",
    }

    base = urlsplit(s.config.base_url)
    expected_origin = f"{base.scheme}://{base.netloc}"

    def check_origin(request: Request) -> None:
        if request.headers.get("origin") != expected_origin:
            raise HTTPException(status_code=403, detail="Cross-site request refused")

    post = {"dependencies": [Depends(check_origin)], "response_class": HTMLResponse}

    def render(request: Request, name: str, context: dict, status: int = 200) -> HTMLResponse:
        return templates.TemplateResponse(request, name, context, status_code=status)

    async def status_partial(request: Request, message: str | None = None) -> HTMLResponse:
        ctx = await views.status_context(s.store, s.runner, s.scheduler)
        ctx["message"] = message
        return render(request, "partials/status.html", ctx)

    async def dashboard(request: Request, banner: str | None = None, status: int = 200):
        ctx = await views.dashboard_context(
            s.store, s.runner, s.scheduler, s.alerts, s.config, s.clock()
        )
        ctx["banner"] = banner
        ctx["message"] = None
        return render(request, "dashboard.html", ctx, status)

    def not_connected_message(conn: views.Connection) -> str | None:
        if conn.state == "reconnect_needed":
            return "Reconnect needed: press Connect."
        if conn.state == "not_connected":
            return "Not connected: press Connect."
        return None

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        return await dashboard(request)

    @app.get("/login")
    async def login():
        return RedirectResponse(authorize_url(s.config, s.pending), status_code=302)

    @app.get("/callback", response_class=HTMLResponse)
    async def callback(request: Request):
        try:
            await handle_callback(
                dict(request.query_params),
                config=s.config,
                pending=s.pending,
                accounts=s.accounts,
                client=s.client,
                store=s.store,
                tokens=s.tokens,
                clock=s.clock,
            )
        except AppError as e:
            log.warning("Login failed: %s", e.code)
            return await dashboard(request, banner=hint_for(e), status=400)
        s.runner.start("manual")
        return RedirectResponse("/", status_code=303)

    @app.get("/status", response_class=HTMLResponse)
    async def status(request: Request):
        response = await status_partial(request)
        if request.query_params.get("polling") and not s.runner.running:
            response.headers["HX-Refresh"] = "true"  # run finished: reload everything
        return response

    @app.post("/run", **post)
    async def run_now(request: Request):
        conn = views.connection(await s.store.get_token())
        if not conn.connected:
            return await status_partial(request, not_connected_message(conn))
        if s.runner.start("manual") is StartResult.ALREADY_RUNNING:
            return await status_partial(request, "A run is already in progress.")
        return await status_partial(request)

    @app.get("/months", response_class=HTMLResponse)
    async def months(request: Request, all: bool = False):
        ctx = await views.months_context(s.store, s.clock(), tz, show_all=all)
        ctx["message"] = None
        return render(request, "partials/months.html", ctx)

    @app.post("/months/{month}/recreate", **post)
    async def recreate(request: Request, month: str):
        if not MONTH.match(month):
            raise HTTPException(status_code=404)
        result = await s.runner.recreate(month)
        message = {
            StartResult.STARTED: f"Recreating {month_name(month)}.",
            StartResult.ALREADY_RUNNING: "A run is in progress. Try again when it finishes.",
            StartResult.REFUSED: f"{month_name(month)} is not deleted.",
        }[result]
        ctx = await views.months_context(s.store, s.clock(), tz, show_all=False)
        ctx["message"] = message
        response = render(request, "partials/months.html", ctx)
        if result is StartResult.STARTED:
            response.headers["HX-Trigger"] = "run-started"
        return response

    @app.post("/backfill/preview", **post)
    async def backfill_preview(request: Request):
        conn = views.connection(await s.store.get_token())
        ctx: dict = {"preview": None, "message": not_connected_message(conn)}
        if conn.connected:
            try:
                ctx["preview"] = [(m, month_name(m), n) for m, n in await s.runner.preview()]
            except AppError as e:
                ctx["message"] = hint_for(e)
        return render(request, "partials/backfill.html", ctx)

    @app.post("/backfill/create", **post)
    async def backfill_create(request: Request):
        conn = views.connection(await s.store.get_token())
        if not conn.connected:
            return await status_partial(request, not_connected_message(conn))
        if s.runner.start("backfill", backfill=True) is StartResult.ALREADY_RUNNING:
            return await status_partial(request, "A run is already in progress.")
        return await status_partial(request, "Backfill started.")

    @app.post("/alerts/test", **post)
    async def alerts_test(request: Request):
        if not s.alerts.configured:
            message = "No alert URL is set (APPRISE_URL)."
        elif await s.alerts.test():
            message = "Test alert sent."
        else:
            message = "The test alert could not be sent. Check APPRISE_URL and the logs."
        ctx = {"settings": views.settings_context(s.config, s.alerts, message)}
        return render(request, "partials/settings.html", ctx)

    @app.post("/disconnect", **post)
    async def disconnect(request: Request):
        await s.store.delete_token()
        s.tokens.clear()
        return await status_partial(request, "Disconnected. Scheduled runs are paused.")

    @app.get("/healthz")
    async def healthz() -> Response:
        h = views.health(
            await s.store.get_token(),
            await s.store.get_meta("managed_since"),
            await s.store.last_ok_run(),
            s.clock(),
        )
        return PlainTextResponse(h.word, status_code=200 if h.ok else 503)

    return app
