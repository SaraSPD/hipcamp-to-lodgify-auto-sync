"""Data types shared across the pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import List, Optional


@dataclass
class Booking:
    """A booking parsed out of a Hipcamp confirmation email.

    Only ``booking_number`` is guaranteed present -- everything else may be
    ``None`` if the email did not match the expected format. Use
    :meth:`missing_required_fields` to check before attempting to create a
    reservation, rather than assuming fields exist.
    """

    booking_number: str

    guest_first_name: Optional[str] = None
    guest_last_name: str = ""
    email: Optional[str] = None
    phone: Optional[str] = None

    arrival: Optional[date] = None
    departure: Optional[date] = None

    adults: int = 1
    children: int = 0
    pets: int = 0

    listing_name: Optional[str] = None
    extras: Optional[str] = None
    total_amount: Optional[Decimal] = None

    # Filled in from the property map once the listing name is matched.
    property_id: Optional[int] = None
    room_type_id: Optional[int] = None

    # Non-fatal problems found while parsing, surfaced in logs so a change to
    # Hipcamp's email format is visible rather than silent.
    warnings: List[str] = field(default_factory=list)

    #: Fields without which Lodgify cannot create a reservation.
    REQUIRED_FIELDS = (
        "guest_first_name",
        "email",
        "arrival",
        "departure",
        "total_amount",
        "property_id",
        "room_type_id",
    )

    @property
    def guest_full_name(self) -> str:
        return f"{self.guest_first_name or ''} {self.guest_last_name}".strip()

    def missing_required_fields(self) -> List[str]:
        """Return the names of required fields that are absent."""
        return [name for name in self.REQUIRED_FIELDS if getattr(self, name) is None]

    def is_complete(self) -> bool:
        return not self.missing_required_fields()

    def nights(self) -> Optional[int]:
        if self.arrival is None or self.departure is None:
            return None
        return (self.departure - self.arrival).days


@dataclass
class BookingResult:
    """Outcome of attempting to sync one booking."""

    booking: Booking
    status: str  # "created" | "skipped" | "failed" | "would_create"
    detail: str = ""
    lodgify_booking_id: Optional[str] = None

    @property
    def succeeded(self) -> bool:
        return self.status in ("created", "would_create")


@dataclass
class RunSummary:
    """Aggregate outcome of a single pipeline run."""

    results: List[BookingResult] = field(default_factory=list)
    dry_run: bool = False

    def _count(self, status: str) -> int:
        return sum(1 for r in self.results if r.status == status)

    @property
    def created(self) -> int:
        return self._count("created") + self._count("would_create")

    @property
    def skipped(self) -> int:
        return self._count("skipped")

    @property
    def failed(self) -> int:
        return self._count("failed")

    @property
    def total(self) -> int:
        return len(self.results)

    def headline(self) -> str:
        """One-line summary suitable for a notification banner."""
        if self.total == 0:
            return "No new bookings"

        parts = []
        if self.created:
            verb = "would be created" if self.dry_run else "created"
            parts.append(f"{self.created} booking{'s' if self.created != 1 else ''} {verb}")
        if self.skipped:
            parts.append(f"{self.skipped} skipped")
        if self.failed:
            parts.append(f"{self.failed} failed")
        return ", ".join(parts)
