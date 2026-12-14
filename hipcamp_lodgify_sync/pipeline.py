"""Orchestration: mailbox -> parse -> Lodgify.

Ordering here is deliberate and is the main correctness property of the
project:

1. Create the reservation in Lodgify.
2. Record it in the ledger.
3. Only then mark the email as read.

Doing it in this order means a crash or API failure leaves the email unread so
the next run retries it, while the ledger prevents that retry from creating a
second reservation. The reverse order -- marking read first -- silently loses
bookings whenever Lodgify is having a bad day.
"""

from __future__ import annotations

import logging
from typing import List, Optional

from .config import Config
from .email_client import EmailClient, FetchedEmail
from .ledger import Ledger
from .lodgify import LodgifyClient, LodgifyError, apply_commission
from .models import Booking, BookingResult, RunSummary
from .parser import parse_booking_email

logger = logging.getLogger(__name__)


def _describe(booking: Booking) -> str:
    parts = [f"#{booking.booking_number}"]
    if booking.guest_full_name:
        parts.append(booking.guest_full_name)
    if booking.arrival and booking.departure:
        parts.append(f"{booking.arrival} to {booking.departure}")
    if booking.listing_name:
        parts.append(booking.listing_name)
    return " | ".join(parts)


def _note_for(booking: Booking, net_total) -> str:
    return (
        f"Imported from Hipcamp booking {booking.booking_number}. "
        f"Guest paid ${booking.total_amount}; net after commission ${net_total}. "
        f"Extras: {booking.extras or 'None'}."
    )


def process_booking(
    booking: Booking,
    config: Config,
    lodgify: Optional[LodgifyClient],
    ledger: Ledger,
    dry_run: bool,
) -> BookingResult:
    """Sync a single parsed booking. Never raises."""
    label = _describe(booking)

    if booking.booking_number != "UNKNOWN" and ledger.already_processed(booking.booking_number):
        existing = ledger.get(booking.booking_number) or {}
        detail = (
            f"already synced on {existing.get('synced_at', 'an earlier run')} "
            f"as Lodgify booking {existing.get('lodgify_booking_id', '?')}"
        )
        logger.info("Skipping %s -- %s", label, detail)
        return BookingResult(booking, "skipped", detail)

    missing = booking.missing_required_fields()
    if missing:
        detail = f"could not parse required field(s): {', '.join(missing)}"
        logger.error("Skipping %s -- %s", label, detail)
        return BookingResult(booking, "skipped", detail)

    net_total = apply_commission(booking.total_amount, config.commission_percent)

    if dry_run:
        detail = (
            f"would create reservation: {label}, "
            f"gross ${booking.total_amount} -> net ${net_total}"
        )
        logger.info("[dry run] %s", detail)
        return BookingResult(booking, "would_create", detail)

    # Raised rather than asserted: an assert disappears under `python -O`, and
    # this invariant is what keeps a non-dry run from silently doing nothing.
    if lodgify is None:
        raise RuntimeError("a Lodgify client is required outside dry-run mode")

    try:
        lodgify_id = lodgify.create_booking(
            booking,
            commission_percent=config.commission_percent,
            currency_code=config.currency_code,
        )
    except LodgifyError as exc:
        logger.error("Failed to create %s -- %s", label, exc)
        return BookingResult(booking, "failed", str(exc))

    # Record before marking the email read: if the process dies here, the
    # unread email will be retried and the ledger will stop a duplicate.
    ledger.record(booking.booking_number, lodgify_id, booking.guest_full_name)
    lodgify.add_note(lodgify_id, _note_for(booking, net_total))

    detail = f"created Lodgify booking {lodgify_id} (net ${net_total})"
    logger.info("Synced %s -- %s", label, detail)
    return BookingResult(booking, "created", detail, lodgify_booking_id=lodgify_id)


def run(
    config: Config,
    dry_run: bool = False,
    unseen_only: bool = True,
    ledger: Optional[Ledger] = None,
) -> RunSummary:
    """Run one full sync pass and return a summary of what happened."""
    summary = RunSummary(dry_run=dry_run)
    ledger = ledger if ledger is not None else Ledger()

    if dry_run:
        logger.info("Dry run: no reservations will be created and no email will be marked read.")

    with EmailClient(
        config.imap_host, config.imap_port, config.imap_user, config.imap_password
    ) as mail:
        mail.select_mailbox(config.mailbox)
        messages: List[FetchedEmail] = mail.fetch_booking_emails(
            subject_filter=config.subject_filter,
            lookback_days=config.lookback_days,
            unseen_only=unseen_only,
        )

        if not messages:
            logger.info("No new booking emails found.")
            return summary

        lodgify = None if dry_run else LodgifyClient(config.lodgify_api_key)
        try:
            for message in messages:
                booking = parse_booking_email(message.body, config)
                result = process_booking(booking, config, lodgify, ledger, dry_run)
                summary.results.append(result)

                # Only a confirmed create retires the email. Skipped bookings
                # stay unread on purpose so the user can act on them.
                if result.status == "created":
                    mail.mark_read(message.uid)
        finally:
            if lodgify is not None:
                lodgify.close()

    return summary


def summary_to_dict(summary: RunSummary) -> dict:
    """Flatten a run summary for the state file / ``--summary`` output."""
    return {
        "dry_run": summary.dry_run,
        "headline": summary.headline(),
        "created": summary.created,
        "skipped": summary.skipped,
        "failed": summary.failed,
        "results": [
            {
                "booking_number": r.booking.booking_number,
                "guest": r.booking.guest_full_name,
                "listing": r.booking.listing_name,
                "status": r.status,
                "detail": r.detail,
                "lodgify_booking_id": r.lodgify_booking_id,
            }
            for r in summary.results
        ],
    }
