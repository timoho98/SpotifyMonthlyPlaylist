"""Builds what the dashboard shows, from the database only (never calls Spotify)."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .chart import likes_chart_svg
from .models import MonthState
from .months import is_past, month_key, month_name, next_month
from .store import MonthRow, RunRow, Store, TokenRow

MONTHS_COLLAPSED = 10
STALE_AFTER = timedelta(hours=48)


def playlist_url(playlist_id: str) -> str:
    return f"https://open.spotify.com/playlist/{playlist_id}"


@dataclass(frozen=True)
class Connection:
    state: str  # "connected", "reconnect_needed", "not_connected"
    display_name: str | None

    @property
    def connected(self) -> bool:
        return self.state == "connected"


def connection(token: TokenRow | None) -> Connection:
    if token is None:
        return Connection("not_connected", None)
    return Connection(token.status, token.display_name or token.owner_id)


@dataclass(frozen=True)
class MonthView:
    month: str
    name: str
    song_count: int | None
    state: str  # label shown on the page
    css: str  # pill style
    url: str | None
    can_recreate: bool
    can_restore: bool = False


def month_views(
    rows: dict[str, MonthRow], likes_per_month: Counter, now: datetime, tz: ZoneInfo
) -> list[MonthView]:
    """Every month from the oldest known one to the current one, newest first."""
    current = month_key(now, tz)
    known = set(rows) | set(likes_per_month)
    if not known:
        return []
    months, m = [], min(known | {current})
    while m <= current:
        months.append(m)
        m = next_month(m)
    out = []
    for m in reversed(months):
        row = rows.get(m)
        likes = likes_per_month.get(m, 0)
        if row is None:
            if likes:
                state, css = (
                    ("Not created yet", "muted") if m == current else ("No playlist", "muted")
                )
            else:
                state, css = "No likes", "none"
            out.append(MonthView(m, month_name(m), likes or None, state, css, None, False))
            continue
        if row.state == MonthState.DELETED:
            state, css = "Deleted", "bad"
        elif row.state == MonthState.LOCKED:
            state, css = (
                ("Locked", "locked") if row.created_by_app else ("Made before this app", "old")
            )
        elif is_past(m, now, tz):
            state, css = "Waiting to lock", "warn"
        else:
            state, css = "Open", "good"
        count = row.song_count if row.song_count is not None else (likes or None)
        url = playlist_url(row.playlist_id) if row.playlist_id else None
        out.append(
            MonthView(
                m,
                month_name(m),
                count,
                state,
                css,
                url,
                can_recreate=row.state == MonthState.DELETED,
                can_restore=row.state == MonthState.DELETED and row.playlist_id is not None,
            )
        )
    return out


@dataclass(frozen=True)
class RecentLike:
    added_at: datetime
    title: str
    artists: str
    month_name: str


@dataclass(frozen=True)
class Health:
    ok: bool
    word: str


def health(
    token: TokenRow | None, managed_since: str | None, last_ok: RunRow | None, now: datetime
) -> Health:
    """/healthz, per the design's "Connection states" table."""
    if token is None:
        return Health(True, "ok") if managed_since is None else Health(False, "disconnected")
    if token.status == "reconnect_needed":
        return Health(False, "reconnect")
    since = last_ok.started_at if last_ok is not None else token.updated_at
    if now - since > STALE_AFTER:
        return Health(False, "stale")
    return Health(True, "ok")


async def status_context(store: Store, runner, scheduler) -> dict:
    runs = await store.recent_runs(limit=1)
    return {
        "conn": connection(await store.get_token()),
        "last_run": runs[0] if runs else None,
        "running": runner.running,
        "next_run": scheduler.next_run_time(),
    }


async def months_context(store: Store, now: datetime, tz: ZoneInfo, show_all: bool) -> dict:
    rows = await store.month_rows()
    likes = Counter(month_key(s.added_at, tz) for s in await store.liked())
    views = month_views(rows, likes, now, tz)
    return {
        "months": views if show_all else views[:MONTHS_COLLAPSED],
        "months_hidden": 0 if show_all else max(len(views) - MONTHS_COLLAPSED, 0),
    }


async def dashboard_context(store: Store, runner, scheduler, alerts, config, now: datetime) -> dict:
    tz = config.tz
    current = month_key(now, tz)
    liked = await store.liked()
    likes = Counter(month_key(s.added_at, tz) for s in liked)
    rows = await store.month_rows()
    ctx = await status_context(store, runner, scheduler)
    ctx.update(await months_context(store, now, tz, show_all=False))
    ctx.update(
        {
            "current_name": month_name(current),
            "this_month": rows.get(current),
            "this_month_likes": likes.get(current, 0),
            "chart_svg": likes_chart_svg(likes, current),
            "recent": [
                RecentLike(s.added_at, s.title, s.artists, month_name(month_key(s.added_at, tz)))
                for s in liked[:20]
            ],
            "runs": await store.recent_runs(limit=30),
            "settings": settings_context(config, alerts),
        }
    )
    return ctx


def settings_context(config, alerts, message: str | None = None) -> dict:
    return {
        "tz": config.tz.key,
        "run_time": f"{config.run_hour:02d}:{config.run_minute:02d}",
        "alerts_configured": alerts.configured,
        "message": message,
    }
