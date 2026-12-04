"""Entry point: python -m spotify_monthly"""

import logging
import os
import sys

import httpx
import uvicorn

from .alerts import Alerts
from .auth import PendingLogins, TokenProvider, utc_now
from .config import Config, load_config
from .errors import ConfigError
from .logs import setup_logging
from .runner import Runner
from .scheduler import Scheduler
from .spotify import SpotifyAccounts, SpotifyClient
from .store import Store
from .web import Services, create_app

log = logging.getLogger("spotify_monthly")


def build(config: Config) -> Services:
    http = httpx.AsyncClient(timeout=httpx.Timeout(20.0))
    store = Store(config.db_path)
    accounts = SpotifyAccounts(http, config.client_id, config.client_secret)
    tokens = TokenProvider(store, accounts, utc_now)
    client = SpotifyClient(http, tokens)
    alerts = Alerts(config.apprise_url)
    runner = Runner(store, client, tokens, alerts, config, utc_now)
    scheduler = Scheduler(config, store, runner, utc_now)
    return Services(
        config=config,
        store=store,
        runner=runner,
        scheduler=scheduler,
        alerts=alerts,
        pending=PendingLogins(utc_now),
        accounts=accounts,
        client=client,
        tokens=tokens,
        clock=utc_now,
        on_close=[http.aclose],
    )


def main() -> int:
    try:
        config = load_config(os.environ)
    except ConfigError as e:
        print("Settings problem:", *e.problems, sep="\n  - ", file=sys.stderr)
        return 1
    setup_logging(config.log_level)
    log.info(
        "Starting: owner=%s tz=%s run_time=%02d:%02d base_url=%s",
        config.owner_id, config.tz.key, config.run_hour, config.run_minute, config.base_url,
    )  # fmt: skip
    app = create_app(build(config))
    # No access log: the login callback URL carries Spotify's one-time code.
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False, log_config=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
