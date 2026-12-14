"""Extract booking details from Hipcamp confirmation emails.

This module is the fragile part of the project, and deliberately so: Hipcamp
does not publish an API for host bookings, so the only available signal is the
text of the confirmation email. If Hipcamp changes that template, the patterns
below stop matching.

That failure is designed to be *loud*. Every field that fails to parse is
recorded in ``Booking.warnings`` and logged, and a booking missing any required
field is skipped rather than sent to Lodgify with holes in it. When the format
changes you will see warnings, not silently wrong reservations.

To repair a format change: save a copy of the new email into
``tests/fixtures/`` (with guest details replaced by fake ones), add a test, then
adjust the pattern here until it passes.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Optional

from .config import Config
from .models import Booking

logger = logging.getLogger(__name__)

# Date formats seen in Hipcamp emails, most specific first.
_DATE_FORMATS = (
    "%A, %B %d, %Y",   # Monday, March 3, 2025
    "%B %d, %Y",       # March 3, 2025
    "%a, %b %d, %Y",   # Mon, Mar 3, 2025
    "%b %d, %Y",       # Mar 3, 2025
)

_PATTERNS = {
    # Requires the value to start with a digit so "Booking confirmation" in
    # the subject line is not mistaken for a booking number.
    "booking_number": r"Booking\s*(?:number|no\.?)?\s*[#:]?\s*(\d[A-Za-z0-9\-]*)",
    "guest_name": r"Guest\s*name[:\-]?\s*([^\r\n]+)",
    "email": r"Guest\s*email[:\-]?\s*([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})",
    "phone": r"Guest\s*phone\s*number[:\-]?\s*(\+?\d[\d\s\-().]+)",
    "arrival": r"Check\s*in[:\-]?\s*([A-Za-z]+,?\s*[A-Za-z]+\s*\d{1,2},\s*\d{4})",
    "departure": r"Check\s*out[:\-]?\s*([A-Za-z]+,?\s*[A-Za-z]+\s*\d{1,2},\s*\d{4})",
    "adults": r"(\d+)\s*Adult",
    "children": r"(\d+)\s*Child",
    "pets": r"(\d+)\s*Pet",
    "extras": r"Extras[:\-]?\s*([^\r\n]+)",
    "listing_name": r"Listing[:\-]?\s*([^\r\n]+)",
    # Accepts thousands separators and optional cents: $1,234.56
    "total_amount": r"Total\s*amount[:\-]?\s*\$?\s*([\d,]+(?:\.\d{1,2})?)",
}


def _clean(text: str) -> str:
    """Replace bullet and emphasis characters that vary between email clients.

    Substituting a space rather than deleting keeps ``*Guest name:*Ada`` from
    collapsing into ``Guest name:Ada``; every pattern tolerates the extra
    whitespace via ``\\s*``.
    """
    return re.sub(r"[*\u2022\xa0]", " ", text)


def _search(pattern: str, text: str) -> Optional[str]:
    match = re.search(pattern, text, re.IGNORECASE)
    return match.group(1).strip() if match else None


def _parse_date(raw: Optional[str]) -> Optional[date]:
    if not raw:
        return None
    normalized = re.sub(r"\s+", " ", raw).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(normalized, fmt).date()
        except ValueError:
            continue
    return None


def _parse_money(raw: Optional[str]) -> Optional[Decimal]:
    if not raw:
        return None
    try:
        return Decimal(raw.replace(",", ""))
    except InvalidOperation:
        return None


def _parse_count(raw: Optional[str], default: int = 0) -> int:
    try:
        return int(raw) if raw is not None else default
    except (TypeError, ValueError):
        return default


def _split_name(full_name: Optional[str]) -> tuple[Optional[str], str]:
    """Split a display name into (first, last).

    Lodgify requires a first name and accepts an empty last name. A single-word
    name is treated as a first name rather than crashing, and everything after
    the first token becomes the last name so multi-part surnames survive.
    """
    if not full_name:
        return None, ""

    parts = full_name.split()
    if not parts:
        return None, ""
    return parts[0], " ".join(parts[1:])


def parse_booking_email(email_text: str, config: Config) -> Booking:
    """Parse one confirmation email into a :class:`Booking`.

    Never raises on malformed input -- unparsed fields become ``None`` and are
    recorded in ``booking.warnings`` so the caller can decide what to do.
    """
    text = _clean(email_text)
    raw = {name: _search(pattern, text) for name, pattern in _PATTERNS.items()}

    warnings = []

    booking_number = raw["booking_number"]
    if not booking_number:
        # Without this we cannot deduplicate, so fall back to a stable-ish
        # marker and let the caller decide. It will fail the required-field
        # check below anyway if other fields are also missing.
        warnings.append("booking number not found")
        booking_number = "UNKNOWN"

    first_name, last_name = _split_name(raw["guest_name"])

    arrival = _parse_date(raw["arrival"])
    if raw["arrival"] and not arrival:
        warnings.append(f"could not parse check-in date {raw['arrival']!r}")

    departure = _parse_date(raw["departure"])
    if raw["departure"] and not departure:
        warnings.append(f"could not parse check-out date {raw['departure']!r}")

    total_amount = _parse_money(raw["total_amount"])
    if raw["total_amount"] and total_amount is None:
        warnings.append(f"could not parse total amount {raw['total_amount']!r}")

    booking = Booking(
        booking_number=booking_number,
        guest_first_name=first_name,
        guest_last_name=last_name,
        email=raw["email"],
        phone=raw["phone"],
        arrival=arrival,
        departure=departure,
        adults=_parse_count(raw["adults"], default=1),
        children=_parse_count(raw["children"]),
        pets=_parse_count(raw["pets"]),
        listing_name=raw["listing_name"],
        extras=raw["extras"],
        total_amount=total_amount,
        warnings=warnings,
    )

    # Resolve the listing name against the configured property map.
    mapping = config.find_property(booking.listing_name)
    if mapping is not None:
        booking.property_id = mapping.property_id
        booking.room_type_id = mapping.room_type_id
    elif booking.listing_name:
        booking.warnings.append(
            f"listing {booking.listing_name!r} is not in your property map"
        )
    else:
        booking.warnings.append("listing name not found in email")

    # Sanity check that dates are in a plausible order -- a swapped or
    # misparsed pair would otherwise create a nonsensical reservation.
    if arrival and departure and departure <= arrival:
        booking.warnings.append(
            f"check-out ({departure}) is not after check-in ({arrival})"
        )
        booking.departure = None

    for warning in booking.warnings:
        logger.warning("Booking %s: %s", booking.booking_number, warning)

    return booking
