"""Entry point: `python -m pkp_ticket_hunter`."""

from __future__ import annotations

import logging
import sys

from pkp_ticket_hunter.bot import build_application
from pkp_ticket_hunter.config import ConfigError, Settings


def main() -> None:
    try:
        settings = Settings.from_env()
    except ConfigError as error:
        sys.exit(f"Configuration error: {error}")

    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    # httpx logs every request at INFO, which would leak the bot token in URLs.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    build_application(settings).run_polling()


if __name__ == "__main__":
    main()
