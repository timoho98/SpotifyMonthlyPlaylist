"""Spotify Web API adapter. The only module that knows endpoint paths and
response field names (as of the February 2026 API; see the design doc's Open
Questions for what was confirmed against the real API).

Never logs or puts in errors: access tokens, refresh tokens, login codes.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import httpx

from .errors import (
    AuthRevoked,
    Forbidden,
    LoginError,
    NotFound,
    RateLimited,
    SpotifyDown,
    SpotifyError,
)
from .models import LikedSong, Playlist
from .months import parse_added_at

API = "https://api.spotify.com/v1"
TOKEN_URL = "https://accounts.spotify.com/api/token"
AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
SCOPES = "user-library-read playlist-read-private playlist-modify-public playlist-modify-private"

MAX_RETRY_AFTER = 120  # seconds; a longer wait fails the run instead
RATE_LIMIT_ATTEMPTS = 3
SERVER_ERROR_WAITS = (1, 2, 4)  # seconds before each retry after a 5xx or network error
CHUNK = 100  # Spotify's limit for URIs per write

log = logging.getLogger(__name__)
Sleep = Callable[[float], Awaitable[None]]


class Tokens(Protocol):
    async def get(self, force: bool = False) -> str: ...


def _spotify_message(resp: httpx.Response) -> str:
    """Spotify's error text, if any, for error details. Never contains tokens."""
    try:
        body = resp.json()
    except ValueError:
        return ""
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        return str(err.get("message") or "")
    if isinstance(err, str):
        return str(body.get("error_description") or err)
    return ""


class SpotifyClient:
    def __init__(self, http: httpx.AsyncClient, tokens: Tokens, sleep: Sleep = asyncio.sleep):
        self._http = http
        self._tokens = tokens
        self._sleep = sleep

    async def _request(
        self,
        method: str,
        url: str,
        *,
        json: Any = None,
        params: dict | None = None,
        access_token: str | None = None,
    ) -> Any:
        if not url.startswith("https://"):
            url = API + url
        what = f"{method} {url.split('?')[0].removeprefix(API)}"
        server_waits = list(SERVER_ERROR_WAITS)
        rate_attempts = 0
        force_refresh = False
        auth_retried = False
        while True:
            token = access_token or await self._tokens.get(force=force_refresh)
            force_refresh = False
            try:
                resp = await self._http.request(
                    method,
                    url,
                    json=json,
                    params=params,
                    headers={"Authorization": f"Bearer {token}"},
                )
            except httpx.TransportError as e:
                if server_waits:
                    await self._sleep(server_waits.pop(0))
                    continue
                raise SpotifyDown(f"{what}: {type(e).__name__}") from None

            status = resp.status_code
            if status == 401:
                if not auth_retried and access_token is None:
                    auth_retried = True
                    force_refresh = True
                    continue
                raise AuthRevoked(f"{what}: HTTP 401 {_spotify_message(resp)}".strip())
            if status == 429:
                rate_attempts += 1
                try:
                    wait = int(resp.headers.get("Retry-After", "1"))
                except ValueError:
                    wait = 1
                if wait > MAX_RETRY_AFTER or rate_attempts >= RATE_LIMIT_ATTEMPTS:
                    raise RateLimited(f"{what}: HTTP 429, Retry-After {wait}s")
                log.info("Rate limited on %s; waiting %ss", what, wait)
                await self._sleep(wait)
                continue
            if status >= 500:
                if server_waits:
                    await self._sleep(server_waits.pop(0))
                    continue
                raise SpotifyDown(f"{what}: HTTP {status}")
            detail = f"{what}: HTTP {status} {_spotify_message(resp)}".strip()
            if status == 403:
                raise Forbidden(detail)
            if status == 404:
                raise NotFound(detail)
            if status >= 400:
                raise SpotifyError(detail)
            return resp.json() if resp.content else None

    async def _pages(self, url: str) -> list[dict]:
        """Every item of a paged list, following `next`."""
        items: list[dict] = []
        next_url: str | None = url
        while next_url:
            page = await self._request("GET", next_url)
            items.extend(page.get("items") or [])
            next_url = page.get("next")
        return items

    # Reads

    async def me(self, access_token: str | None = None) -> dict:
        """The logged-in user: {"id": ..., "display_name": ...}."""
        return await self._request("GET", "/me", access_token=access_token)

    async def liked_songs(self) -> tuple[list[LikedSong], int]:
        """All Liked Songs, and how many entries were skipped (local files or no URI)."""
        songs: list[LikedSong] = []
        skipped = 0
        for entry in await self._pages("/me/tracks?limit=50"):
            track = entry.get("track")
            if not track or not track.get("uri") or track.get("is_local"):
                skipped += 1
                continue
            songs.append(
                LikedSong(
                    uri=track["uri"],
                    added_at=parse_added_at(entry["added_at"]),
                    title=track.get("name") or "",
                    artists=", ".join(a.get("name", "") for a in track.get("artists") or []),
                    album=(track.get("album") or {}).get("name") or "",
                )
            )
        return songs, skipped

    async def my_playlists(self) -> list[Playlist]:
        """Every playlist in the owner's library (owned and followed)."""
        return [
            Playlist(
                id=p["id"],
                name=p.get("name") or "",
                owner_id=(p.get("owner") or {}).get("id") or "",
                description=p.get("description"),
                item_count=(p.get("items") or {}).get("total"),  # display only: can be stale
            )
            for p in await self._pages("/me/playlists?limit=50")
            if p
        ]

    async def item_count(self, playlist_id: str) -> int:
        """The playlist's real song count, read by ID."""
        page = await self._request("GET", f"/playlists/{playlist_id}/items?limit=1")
        return int(page.get("total") or 0)

    async def playlist_item_uris(self, playlist_id: str) -> list[str]:
        """The playlist's songs in order. Entries with no song are skipped."""
        uris = []
        for entry in await self._pages(f"/playlists/{playlist_id}/items?limit=50"):
            item = entry.get("item")  # "track" is the deprecated duplicate; not read
            if item and item.get("uri"):
                uris.append(item["uri"])
        return uris

    # Writes

    async def create_playlist(self, name: str, description: str) -> Playlist:
        # No "public" field: Spotify ignored it in testing and every playlist is public.
        p = await self._request(
            "POST", "/me/playlists", json={"name": name, "description": description}
        )
        return Playlist(
            id=p["id"],
            name=p.get("name") or name,
            owner_id=(p.get("owner") or {}).get("id") or "",
            description=p.get("description"),
            item_count=0,
        )

    async def replace_items(self, playlist_id: str, uris: list[str]) -> None:
        """Sets the playlist's songs to exactly `uris`, in order."""
        await self._request("PUT", f"/playlists/{playlist_id}/items", json={"uris": uris[:CHUNK]})
        await self.append_items(playlist_id, uris[CHUNK:])

    # Library (used only by the one-off `readd` command)

    async def in_library(self, playlist_id: str) -> bool:
        found = await self._request(
            "GET", "/me/library/contains", params={"uris": f"spotify:playlist:{playlist_id}"}
        )
        return bool(found and found[0])

    async def remove_from_library(self, playlist_id: str) -> None:
        await self._request(
            "DELETE", "/me/library", params={"uris": f"spotify:playlist:{playlist_id}"}
        )

    async def save_to_library(self, playlist_id: str) -> None:
        await self._request(
            "PUT", "/me/library", params={"uris": f"spotify:playlist:{playlist_id}"}
        )

    async def append_items(self, playlist_id: str, uris: list[str]) -> None:
        for i in range(0, len(uris), CHUNK):
            await self._request(
                "POST", f"/playlists/{playlist_id}/items", json={"uris": uris[i : i + CHUNK]}
            )


class SpotifyAccounts:
    """Spotify's token endpoint (login code exchange and refresh)."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        client_id: str,
        client_secret: str,
        sleep: Sleep = asyncio.sleep,
    ):
        self._http = http
        self._auth = httpx.BasicAuth(client_id, client_secret)
        self._sleep = sleep

    async def _token(self, form: dict[str, str], on_bad_request: type[Exception]) -> dict:
        server_waits = list(SERVER_ERROR_WAITS)
        while True:
            try:
                resp = await self._http.post(TOKEN_URL, data=form, auth=self._auth)
            except httpx.TransportError as e:
                if server_waits:
                    await self._sleep(server_waits.pop(0))
                    continue
                raise SpotifyDown(f"token endpoint: {type(e).__name__}") from None
            if resp.status_code >= 500:
                if server_waits:
                    await self._sleep(server_waits.pop(0))
                    continue
                raise SpotifyDown(f"token endpoint: HTTP {resp.status_code}")
            if resp.status_code == 200:
                return resp.json()
            message = _spotify_message(resp)
            try:
                error = resp.json().get("error")
            except ValueError:
                error = None
            if error == "invalid_grant" and on_bad_request is AuthRevoked:
                raise AuthRevoked(f"token refresh: {message}")
            if error == "invalid_client":
                raise Forbidden(f"token endpoint: invalid client ID or secret ({message})")
            raise on_bad_request(f"token endpoint: HTTP {resp.status_code} {message}".strip())

    async def exchange_code(self, code: str, redirect_uri: str) -> dict:
        """Login code -> {"access_token", "refresh_token", "expires_in", ...}."""
        return await self._token(
            {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri},
            LoginError,
        )

    async def refresh(self, refresh_token: str) -> dict:
        """-> {"access_token", "expires_in", and sometimes a new "refresh_token"}."""
        return await self._token(
            {"grant_type": "refresh_token", "refresh_token": refresh_token}, AuthRevoked
        )
