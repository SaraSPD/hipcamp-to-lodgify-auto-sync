"""Pipeline orchestration tests.

The ordering guarantee -- create, record, *then* mark read -- is the property
these tests exist to protect. Getting it backwards silently loses bookings
whenever Lodgify is unavailable, which is exactly the bug this project was
rewritten to fix.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from conftest import make_config

from hipcamp_lodgify_sync.ledger import Ledger
from hipcamp_lodgify_sync.lodgify import LodgifyError
from hipcamp_lodgify_sync.models import Booking
from hipcamp_lodgify_sync.pipeline import process_booking, run


def make_booking(**overrides) -> Booking:
    defaults = dict(
        booking_number="84213771",
        guest_first_name="Ada",
        guest_last_name="Lovelace",
        email="ada@example.com",
        phone="+15550104477",
        arrival=date(2025, 3, 3),
        departure=date(2025, 3, 5),
        listing_name="Sunrise Airstream",
        total_amount=Decimal("412.50"),
        property_id=100003,
        room_type_id=200003,
    )
    defaults.update(overrides)
    return Booking(**defaults)


def make_ledger(tmp_path) -> Ledger:
    return Ledger(tmp_path / "ledger.json")


# -- Single booking ----------------------------------------------------------

def test_successful_booking_is_created_and_recorded(tmp_path):
    ledger = make_ledger(tmp_path)
    lodgify = MagicMock()
    lodgify.create_booking.return_value = "LODG-1"

    result = process_booking(make_booking(), make_config(), lodgify, ledger, dry_run=False)

    assert result.status == "created"
    assert result.lodgify_booking_id == "LODG-1"
    assert ledger.already_processed("84213771")
    lodgify.add_note.assert_called_once()


def test_already_synced_booking_is_skipped(tmp_path):
    ledger = make_ledger(tmp_path)
    ledger.record("84213771", "LODG-1", "Ada Lovelace")
    lodgify = MagicMock()

    result = process_booking(make_booking(), make_config(), lodgify, ledger, dry_run=False)

    assert result.status == "skipped"
    assert "already synced" in result.detail
    lodgify.create_booking.assert_not_called()


def test_incomplete_booking_is_skipped_not_sent(tmp_path):
    """An unmapped listing must never be posted with a null property ID."""
    ledger = make_ledger(tmp_path)
    lodgify = MagicMock()

    result = process_booking(
        make_booking(property_id=None, room_type_id=None),
        make_config(), lodgify, ledger, dry_run=False,
    )

    assert result.status == "skipped"
    assert "property_id" in result.detail
    lodgify.create_booking.assert_not_called()


def test_lodgify_failure_is_reported_and_not_recorded(tmp_path):
    ledger = make_ledger(tmp_path)
    lodgify = MagicMock()
    lodgify.create_booking.side_effect = LodgifyError("Lodgify is unavailable")

    result = process_booking(make_booking(), make_config(), lodgify, ledger, dry_run=False)

    assert result.status == "failed"
    # Not recorded, so the next run retries it.
    assert not ledger.already_processed("84213771")


def test_dry_run_never_calls_lodgify(tmp_path):
    ledger = make_ledger(tmp_path)

    result = process_booking(make_booking(), make_config(), None, ledger, dry_run=True)

    assert result.status == "would_create"
    assert not ledger.already_processed("84213771")


def test_commission_is_applied_to_the_reported_total(tmp_path):
    ledger = make_ledger(tmp_path)
    result = process_booking(
        make_booking(), make_config(commission_percent=Decimal("15")),
        None, ledger, dry_run=True,
    )
    assert "350.63" in result.detail


# -- Full run ----------------------------------------------------------------

class FakeEmailClient:
    """Stands in for EmailClient, recording which messages were marked read."""

    def __init__(self, messages):
        self.messages = messages
        self.marked_read = []
        self.selected = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return None

    def select_mailbox(self, mailbox):
        self.selected = mailbox

    def fetch_booking_emails(self, **kwargs):
        return self.messages

    def mark_read(self, uid):
        self.marked_read.append(uid)


def fake_message(uid, body):
    message = MagicMock()
    message.uid = uid
    message.body = body
    return message


BOOKING_EMAIL = (
    "Booking number: 84213771\n"
    "Listing: Sunrise Airstream\n"
    "Guest name: Ada Lovelace\n"
    "Guest email: ada@example.com\n"
    "Check in: March 3, 2025\n"
    "Check out: March 5, 2025\n"
    "2 Adults\n"
    "Total amount: $412.50\n"
)

UNMAPPED_EMAIL = BOOKING_EMAIL.replace("Sunrise Airstream", "Not A Known Listing").replace(
    "84213771", "84213999"
)


def test_email_is_marked_read_only_after_a_successful_create(tmp_path):
    mail = FakeEmailClient([fake_message("1", BOOKING_EMAIL)])
    lodgify = MagicMock()
    lodgify.create_booking.return_value = "LODG-1"

    with patch("hipcamp_lodgify_sync.pipeline.EmailClient", return_value=mail), \
         patch("hipcamp_lodgify_sync.pipeline.LodgifyClient", return_value=lodgify):
        summary = run(make_config(), ledger=make_ledger(tmp_path))

    assert summary.created == 1
    assert mail.marked_read == ["1"]


def test_email_stays_unread_when_lodgify_fails(tmp_path):
    """This is the regression guard: a failed booking must remain retryable."""
    mail = FakeEmailClient([fake_message("1", BOOKING_EMAIL)])
    lodgify = MagicMock()
    lodgify.create_booking.side_effect = LodgifyError("boom")

    with patch("hipcamp_lodgify_sync.pipeline.EmailClient", return_value=mail), \
         patch("hipcamp_lodgify_sync.pipeline.LodgifyClient", return_value=lodgify):
        summary = run(make_config(), ledger=make_ledger(tmp_path))

    assert summary.failed == 1
    assert mail.marked_read == []


def test_unmapped_listing_stays_unread_for_the_user_to_notice(tmp_path):
    mail = FakeEmailClient([fake_message("1", UNMAPPED_EMAIL)])
    lodgify = MagicMock()

    with patch("hipcamp_lodgify_sync.pipeline.EmailClient", return_value=mail), \
         patch("hipcamp_lodgify_sync.pipeline.LodgifyClient", return_value=lodgify):
        summary = run(make_config(), ledger=make_ledger(tmp_path))

    assert summary.skipped == 1
    assert mail.marked_read == []


def test_rerunning_does_not_create_a_duplicate(tmp_path):
    ledger = make_ledger(tmp_path)
    lodgify = MagicMock()
    lodgify.create_booking.return_value = "LODG-1"

    for _ in range(2):
        mail = FakeEmailClient([fake_message("1", BOOKING_EMAIL)])
        with patch("hipcamp_lodgify_sync.pipeline.EmailClient", return_value=mail), \
             patch("hipcamp_lodgify_sync.pipeline.LodgifyClient", return_value=lodgify):
            run(make_config(), ledger=ledger)

    assert lodgify.create_booking.call_count == 1


def test_dry_run_marks_nothing_read(tmp_path):
    mail = FakeEmailClient([fake_message("1", BOOKING_EMAIL)])

    with patch("hipcamp_lodgify_sync.pipeline.EmailClient", return_value=mail):
        summary = run(make_config(), dry_run=True, ledger=make_ledger(tmp_path))

    assert summary.created == 1
    assert mail.marked_read == []


def test_empty_mailbox_produces_an_empty_summary(tmp_path):
    mail = FakeEmailClient([])

    with patch("hipcamp_lodgify_sync.pipeline.EmailClient", return_value=mail):
        summary = run(make_config(), ledger=make_ledger(tmp_path))

    assert summary.total == 0
    assert summary.headline() == "No new bookings"
