"""Entry point: python -m spotify_monthly

So far this only loads the settings and sets up logging. The store, Spotify
client, runner, scheduler and web app are wired in here in Phase 5.
"""

import logging
import os
import sys

from .config import load_config
from .errors import ConfigError
from .logs import setup_logging


def main() -> int:
    try:
        config = load_config(os.environ)
    except ConfigError as e:
        print("Settings problem:", *e.problems, sep="\n  - ", file=sys.stderr)
        return 1
    setup_logging(config.log_level)
    logging.getLogger("spotify_monthly").info(
        "Settings loaded: owner=%s tz=%s run_time=%02d:%02d base_url=%s",
        config.owner_id, config.tz.key, config.run_hour, config.run_minute, config.base_url,
    )  # fmt: skip
    logging.getLogger("spotify_monthly").warning("The web app is not built yet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
