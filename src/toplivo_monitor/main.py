from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import Optional, Sequence

from .config import ConfigError, load_runtime_settings
from .logging import configure_logging, log_dependency_versions


LOGGER = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="toplivo-monitor",
        description="Monitor fuel availability on toplivo.rk.gov.ru and notify via Telegram.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("show-config", help="Print effective configuration with secrets redacted.")
    subparsers.add_parser("check-now", help="Run a single fetch + notify cycle.")
    subparsers.add_parser("city-summary", help="Fetch the full station catalog and print city counts.")
    subparsers.add_parser("run", help="Run the monitor loop forever.")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # Configure bootstrap logging first so config parsing errors are visible.
    configure_logging(level_name="DEBUG")
    try:
        settings = load_runtime_settings()
    except ConfigError as error:
        LOGGER.error(
            "[main.main] Invalid configuration",
            extra={"error": str(error)},
        )
        return 2

    configure_logging(level_name=settings.log_level)
    log_dependency_versions()
    settings.ensure_runtime_directories()

    LOGGER.info(
        "[main.main] Command starting",
        extra={"command": args.command, "dry_run": settings.dry_run},
    )

    if args.command == "show-config":
        print(json.dumps(settings.redacted_dict(), ensure_ascii=False, indent=2))
        LOGGER.debug(
            "[main.main] Configuration displayed",
            extra={"command": args.command},
        )
        return 0

    if args.command == "check-now":
        from .scheduler import run_check_now

        return run_check_now(settings)

    if args.command == "city-summary":
        from .scheduler import run_city_summary

        return run_city_summary(settings)

    if args.command == "run":
        from .scheduler import run_monitor_loop

        return run_monitor_loop(settings)

    LOGGER.error(
        "[main.main] Unknown command received",
        extra={"command": args.command},
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
