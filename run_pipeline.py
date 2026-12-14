#!/usr/bin/env python3
"""Sync Hipcamp booking-confirmation emails into Lodgify reservations.

This is the entry point that gets scheduled. It is not a server: it wakes,
does one pass, and exits.

    python run_pipeline.py              # normal run
    python run_pipeline.py --dry-run    # report what would happen, change nothing
    python run_pipeline.py --summary    # print the result of the last run
"""

from __future__ import annotations

import argparse
import logging
import sys

from hipcamp_lodgify_sync import notify
from hipcamp_lodgify_sync.config import PROJECT_ROOT, ConfigError, load_config
from hipcamp_lodgify_sync.email_client import EmailError
from hipcamp_lodgify_sync.ledger import load_last_run, save_last_run
from hipcamp_lodgify_sync.lodgify import LodgifyError
from hipcamp_lodgify_sync.pipeline import run, summary_to_dict

LOG_PATH = PROJECT_ROOT / "logs" / "sync.log"

EXIT_OK = 0
EXIT_CONFIG_ERROR = 2
EXIT_RUN_ERROR = 1


def configure_logging(verbose: bool = False) -> None:
    """Log to stdout (visible when run by hand) and to a file (for scheduled runs)."""
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    try:
        handlers.append(logging.FileHandler(LOG_PATH, encoding="utf-8"))
    except OSError as exc:
        print(f"Warning: could not open log file {LOG_PATH}: {exc}", file=sys.stderr)

    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s  %(levelname)-7s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
    )
    # The HTTP library is noisy at DEBUG and would bury our own output.
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def print_last_run() -> int:
    data = load_last_run()
    if not data:
        print("No previous run recorded yet.")
        return EXIT_OK

    print(f"Last run finished: {data.get('finished_at', 'unknown')}")
    print(f"Result: {data.get('headline', 'unknown')}")
    for entry in data.get("results", []):
        print(
            f"  [{entry.get('status')}] #{entry.get('booking_number')} "
            f"{entry.get('guest') or ''} -- {entry.get('detail')}"
        )
    return EXIT_OK


def notify_result(summary, dry_run: bool) -> None:
    """Send a desktop banner, but only when there is something worth reporting.

    Staying silent on empty runs is what keeps the notification meaningful --
    a banner every ten minutes saying "nothing happened" gets muted within a
    day, and then the failures get missed too.
    """
    if summary.total == 0:
        return

    title = "Hipcamp Sync" + (" (dry run)" if dry_run else "")
    if summary.failed:
        notify.send(title, summary.headline(), subtitle="Check the log for details")
    elif summary.created or summary.skipped:
        notify.send(title, summary.headline())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync Hipcamp booking emails into Lodgify.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse and report what would be created, without calling Lodgify "
             "or marking any email as read.",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="Print the result of the most recent run and exit.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Also consider emails already marked as read (the ledger still "
             "prevents duplicates). Useful for backfilling.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose logging.")
    args = parser.parse_args(argv)

    if args.summary:
        return print_last_run()

    configure_logging(args.verbose)
    log = logging.getLogger("run_pipeline")

    try:
        config = load_config()
    except ConfigError as exc:
        log.error("Configuration problem:\n%s", exc)
        notify.send("Hipcamp Sync", "Configuration problem -- see log")
        return EXIT_CONFIG_ERROR

    try:
        summary = run(config, dry_run=args.dry_run, unseen_only=not args.all)
    except EmailError as exc:
        log.error("Mailbox problem: %s", exc)
        notify.send("Hipcamp Sync", "Could not read the mailbox -- see log")
        return EXIT_RUN_ERROR
    except LodgifyError as exc:
        log.error("Lodgify problem: %s", exc)
        notify.send("Hipcamp Sync", "Lodgify error -- see log")
        return EXIT_RUN_ERROR
    except KeyboardInterrupt:
        log.warning("Interrupted by user.")
        return EXIT_RUN_ERROR

    log.info("Done: %s", summary.headline())

    if not args.dry_run:
        save_last_run(summary_to_dict(summary))
    notify_result(summary, args.dry_run)

    return EXIT_RUN_ERROR if summary.failed else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
