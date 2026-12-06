"""One-off: take one of the app's playlists out of your library and put it
straight back, so Spotify's "Recently added" sort puts it on top.

    docker exec spotify-monthly python -m spotify_monthly.readd 2026-12

Uses the app's stored login. Running it again is safe: if the playlist is
already out of the library (say the first try stopped halfway), it only adds
it back. Refuses while a run is in progress.
"""

import asyncio
import os
import sys

import httpx

from .auth import TokenProvider, utc_now
from .config import Config, load_config
from .errors import AppError, ConfigError
from .months import month_name
from .spotify import SpotifyAccounts, SpotifyClient
from .store import Store
from .web import MONTH


async def readd(month: str, store: Store, client: SpotifyClient, out=print) -> bool:
    runs = await store.recent_runs(1)
    if runs and runs[0].result is None:
        out("A run is in progress. Try again when it finishes.")
        return False
    row = (await store.month_rows()).get(month)
    if row is None or not row.created_by_app or row.playlist_id is None:
        out(f"{month_name(month)} is not a playlist this app made.")
        return False
    if row.state == "deleted":
        out(f"{month_name(month)} is marked deleted. Press Recreate on the page instead.")
        return False
    name = month_name(month)
    if await client.in_library(row.playlist_id):
        await client.remove_from_library(row.playlist_id)
        out(f"Removed {name} from your library.")
    else:
        out(f"{name} was not in your library.")
    await client.save_to_library(row.playlist_id)
    if not await client.in_library(row.playlist_id):
        out(f"Spotify did not add {name} back. Run this command again.")
        return False
    out(f'Added {name} back. It should now be at the top of "Recently added".')
    return True


async def _main(config: Config, month: str) -> int:
    store = Store(config.db_path)
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0)) as http:
        accounts = SpotifyAccounts(http, config.client_id, config.client_secret)
        client = SpotifyClient(http, TokenProvider(store, accounts, utc_now))
        try:
            return 0 if await readd(month, store, client) else 1
        except AppError as e:
            print(f"Failed: {e}. Run this command again; it is safe to repeat.")
            return 1
        finally:
            store.close()


def main(argv: list[str]) -> int:
    if len(argv) != 1 or not MONTH.match(argv[0]):
        print("Usage: python -m spotify_monthly.readd YYYY-MM", file=sys.stderr)
        return 2
    try:
        config = load_config(os.environ)
    except ConfigError as e:
        print("Settings problem:", *e.problems, sep="\n  - ", file=sys.stderr)
        return 1
    return asyncio.run(_main(config, argv[0]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
