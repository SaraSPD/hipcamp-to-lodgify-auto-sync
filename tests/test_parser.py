"""Parser tests.

These are the tests that matter most: if Hipcamp changes its email template,
this is where the breakage shows up first. When that happens, add the new
format as a fixture and extend these cases rather than patching blind.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from conftest import load_fixture, make_config

from hipcamp_lodgify_sync.parser import parse_booking_email


def test_parses_a_standard_booking(config):
    booking = parse_booking_email(load_fixture("booking_standard.txt"), config)

    assert booking.booking_number == "84213771"
    assert booking.guest_first_name == "Ada"
    assert booking.guest_last_name == "Lovelace"
    assert booking.email == "ada.lovelace@example.com"
    assert booking.phone.startswith("+1")
    assert booking.arrival == date(2025, 3, 3)
    assert booking.departure == date(2025, 3, 5)
    assert booking.adults == 2
    assert booking.children == 1
    assert booking.pets == 1
    assert booking.extras == "2 Bundles of Firewood"
    assert booking.total_amount == Decimal("412.50")
    assert booking.is_complete()
    assert booking.nights() == 2


def test_longest_property_match_wins(config):
    """"Sunrise Airstream" and "Sunrise Airstream by the Bay" both match the
    listing line; the more specific mapping must be the one chosen."""
    booking = parse_booking_email(load_fixture("booking_standard.txt"), config)

    assert booking.property_id == 100003
    assert booking.room_type_id == 200003


def test_cents_are_not_dropped(config):
    booking = parse_booking_email(load_fixture("booking_standard.txt"), config)
    assert booking.total_amount == Decimal("412.50")
    assert booking.total_amount != Decimal("412")


def test_thousands_separator_and_bullet_formatting(config):
    booking = parse_booking_email(load_fixture("booking_formatted.txt"), config)

    assert booking.booking_number == "84213774"
    assert booking.total_amount == Decimal("1234.56")
    assert booking.adults == 3
    assert booking.children == 2
    assert booking.pets == 0
    # Multi-part surnames survive intact.
    assert booking.guest_first_name == "Katherine"
    assert booking.guest_last_name == "Johnson de Silva"
    assert booking.arrival == date(2025, 6, 6)
    assert booking.is_complete()


def test_single_word_guest_name_does_not_crash(config):
    booking = parse_booking_email(load_fixture("booking_minimal.txt"), config)

    assert booking.guest_first_name == "Grace"
    assert booking.guest_last_name == ""
    assert booking.guest_full_name == "Grace"


def test_optional_fields_absent(config):
    booking = parse_booking_email(load_fixture("booking_minimal.txt"), config)

    assert booking.phone is None
    assert booking.extras is None
    assert booking.children == 0
    assert booking.pets == 0
    assert booking.adults == 1
    assert booking.total_amount == Decimal("95")
    # Missing optional fields must not block the booking.
    assert booking.is_complete()


def test_unmapped_listing_is_flagged_not_guessed(config):
    booking = parse_booking_email(load_fixture("booking_unknown_listing.txt"), config)

    assert booking.property_id is None
    assert booking.room_type_id is None
    assert not booking.is_complete()
    assert "property_id" in booking.missing_required_fields()
    assert any("not in your property map" in w for w in booking.warnings)


def test_garbage_input_returns_warnings_rather_than_raising(config):
    booking = parse_booking_email("Hello, this is not a booking email.", config)

    assert booking.booking_number == "UNKNOWN"
    assert not booking.is_complete()
    assert booking.warnings


def test_checkout_before_checkin_is_rejected(config):
    email = (
        "Booking number: 999\n"
        "Listing: Sunrise Airstream\n"
        "Guest name: Test Guest\n"
        "Guest email: test@example.com\n"
        "Check in: March 10, 2025\n"
        "Check out: March 8, 2025\n"
        "1 Adult\n"
        "Total amount: $100\n"
    )
    booking = parse_booking_email(email, make_config())

    assert booking.departure is None
    assert not booking.is_complete()
    assert any("not after check-in" in w for w in booking.warnings)


def test_subject_line_is_not_mistaken_for_booking_number(config):
    """The words "booking confirmation" appear before the real number."""
    booking = parse_booking_email(load_fixture("booking_standard.txt"), config)
    assert booking.booking_number == "84213771"


def test_unparseable_date_is_reported(config):
    email = (
        "Booking number: 555\n"
        "Listing: Sunrise Airstream\n"
        "Guest name: Test Guest\n"
        "Guest email: test@example.com\n"
        "Check in: Someday, Month 99, 2025\n"
        "Check out: March 8, 2025\n"
        "Total amount: $100\n"
    )
    booking = parse_booking_email(email, make_config())

    assert booking.arrival is None
    assert not booking.is_complete()
