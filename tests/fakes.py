"""Test doubles: an in-memory Spotify and a settable clock."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from spotify_monthly.errors import (
    AuthRevoked,
    Forbidden,
    RateLimited,
    SpotifyDown,
)
from spotify_monthly.models import LikedSong, Playlist

FAILURES = {
    401: AuthRevoked,
    403: Forbidden,
    429: RateLimited,
    500: SpotifyDown,
}


class FakeAccounts:
    """Stand-in for SpotifyAccounts. Set refresh_error to make refreshes fail."""

    def __init__(self):
        self.refresh_error: Exception | None = None
        self.refreshes = 0

    async def refresh(self, refresh_token: str) -> dict:
        self.refreshes += 1
        if self.refresh_error is not None:
            raise self.refresh_error
        return {"access_token": "access", "expires_in": 3600}

    async def exchange_code(self, code: str, redirect_uri: str) -> dict:
        return {"access_token": "access", "refresh_token": "refresh", "expires_in": 3600}


class SimulatedCrash(BaseException):
    """Stands in for the process dying. BaseException, so app code cannot catch it."""


class FakeClock:
    def __init__(self, now: datetime | None = None):
        self.now = now or datetime(2026, 12, 15, 20, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


@dataclass
class FakePlaylist:
    id: str
    name: str
    owner_id: str
    description: str | None
    uris: list[str] = field(default_factory=list)


class FakeSpotify:
    """In-memory stand-in for SpotifyClient.

    fail: method name -> HTTP status (401, 403, 429 or 500) to raise on its next call.
    hidden: playlist IDs left out of my_playlists (as if unfollowed).
    crash_after_create: raise SimulatedCrash right after create_playlist succeeds.
    calls: every write, as (method, playlist_id, detail).
    """

    def __init__(self, owner_id: str = "owner", display_name: str = "Owner"):
        self.owner_id = owner_id
        self.display_name = display_name
        self.liked: list[LikedSong] = []
        self.skipped_local = 0
        self.playlists: dict[str, FakePlaylist] = {}
        self.fail: dict[str, int] = {}
        self.hidden: set[str] = set()
        self.crash_after_create = False
        self.calls: list[tuple] = []
        self._next_id = 1

    def _maybe_fail(self, method: str) -> None:
        status = self.fail.pop(method, None)
        if status is not None:
            raise FAILURES[status](f"fake {method}: HTTP {status}")

    def add_playlist(self, name: str, description: str | None = None, uris=(), owner=None) -> str:
        pid = f"p{self._next_id}"
        self._next_id += 1
        self.playlists[pid] = FakePlaylist(
            pid, name, owner or self.owner_id, description, list(uris)
        )
        return pid

    def writes(self) -> list[tuple]:
        return list(self.calls)

    # SpotifyClient interface

    async def me(self, access_token: str | None = None) -> dict:
        self._maybe_fail("me")
        return {"id": self.owner_id, "display_name": self.display_name}

    async def liked_songs(self) -> tuple[list[LikedSong], int]:
        self._maybe_fail("liked_songs")
        return sorted(self.liked, key=lambda s: s.added_at, reverse=True), self.skipped_local

    async def my_playlists(self) -> list[Playlist]:
        self._maybe_fail("my_playlists")
        return [
            Playlist(p.id, p.name, p.owner_id, p.description, len(p.uris))
            for p in self.playlists.values()
            if p.id not in self.hidden
        ]

    async def item_count(self, playlist_id: str) -> int:
        self._maybe_fail("item_count")
        return len(self.playlists[playlist_id].uris)

    async def playlist_item_uris(self, playlist_id: str) -> list[str]:
        self._maybe_fail("playlist_item_uris")
        return list(self.playlists[playlist_id].uris)

    async def create_playlist(self, name: str, description: str) -> Playlist:
        self._maybe_fail("create_playlist")
        pid = self.add_playlist(name, description)
        self.calls.append(("create_playlist", pid, name))
        if self.crash_after_create:
            raise SimulatedCrash()
        return Playlist(pid, name, self.owner_id, description, 0)

    async def replace_items(self, playlist_id: str, uris: list[str]) -> None:
        self._maybe_fail("replace_items")
        self.playlists[playlist_id].uris = list(uris)
        self.calls.append(("replace_items", playlist_id, len(uris)))

    async def append_items(self, playlist_id: str, uris: list[str]) -> None:
        self._maybe_fail("append_items")
        self.playlists[playlist_id].uris.extend(uris)
        self.calls.append(("append_items", playlist_id, len(uris)))

    async def save_to_library(self, playlist_id: str) -> None:
        self._maybe_fail("save_to_library")
        self.calls.append(("save_to_library", playlist_id, None))
        if playlist_id in self.playlists:  # an unknown ID is accepted and ignored
            self.hidden.discard(playlist_id)

    async def in_library(self, playlist_id: str) -> bool:
        self._maybe_fail("in_library")
        return playlist_id in self.playlists and playlist_id not in self.hidden
