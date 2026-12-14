"""Lodgify API client.

Scope is intentionally narrow: list properties (so the setup wizard can offer
real names instead of numeric IDs), and create a reservation with a note.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, List

import requests

from .models import Booking

logger = logging.getLogger(__name__)

API_BASE = "https://api.lodgify.com"
REQUEST_TIMEOUT = 30  # seconds; without this a hung connection stalls the job forever
MAX_ATTEMPTS = 3
RETRY_STATUSES = {429, 500, 502, 503, 504}


class LodgifyError(Exception):
    """Raised when Lodgify rejects a request or cannot be reached."""


@dataclass
class LodgifyRoomType:
    room_type_id: int
    name: str


@dataclass
class LodgifyProperty:
    property_id: int
    name: str
    room_types: List[LodgifyRoomType]


def apply_commission(total: Decimal, commission_percent: Decimal) -> Decimal:
    """Reduce a gross total by a commission percentage.

    ``commission_percent`` is expressed as a whole number: 15 means 15%.
    Rounded to cents with ROUND_HALF_UP, which is what people expect of money
    (Python's default banker's rounding would turn 0.125 into 0.12).
    """
    net = total * (Decimal(100) - commission_percent) / Decimal(100)
    return net.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class LodgifyClient:
    def __init__(self, api_key: str, base_url: str = API_BASE) -> None:
        if not api_key:
            raise LodgifyError("A Lodgify API key is required.")
        self.base_url = base_url.rstrip("/")
        self._session = requests.Session()
        self._session.headers.update(
            {
                "accept": "application/json",
                "content-type": "application/*+json",
                "X-ApiKey": api_key,
            }
        )

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> "LodgifyClient":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # -- transport -----------------------------------------------------------

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        """Issue a request, retrying transient failures with backoff."""
        url = f"{self.base_url}{path}"
        last_error = ""

        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = self._session.request(
                    method, url, timeout=REQUEST_TIMEOUT, **kwargs
                )
            except requests.RequestException as exc:
                last_error = f"network error: {exc}"
            else:
                if response.status_code not in RETRY_STATUSES:
                    return response
                last_error = f"HTTP {response.status_code}: {response.text[:200]}"

            if attempt < MAX_ATTEMPTS:
                delay = 2 ** attempt  # 2s, then 4s
                logger.warning(
                    "Lodgify %s %s failed (%s); retrying in %ds (attempt %d/%d)",
                    method, path, last_error, delay, attempt, MAX_ATTEMPTS,
                )
                time.sleep(delay)

        raise LodgifyError(
            f"Lodgify {method} {path} failed after {MAX_ATTEMPTS} attempts. {last_error}"
        )

    # -- operations ----------------------------------------------------------

    def verify_credentials(self) -> None:
        """Raise :class:`LodgifyError` if the API key is not usable."""
        response = self._request("GET", "/v2/properties", params={"limit": 1})
        if response.status_code in (401, 403):
            raise LodgifyError(
                "Lodgify rejected this API key. Check it in the Lodgify "
                "dashboard under Settings -> Public API."
            )
        if not response.ok:
            raise LodgifyError(
                f"Unexpected response from Lodgify (HTTP {response.status_code}): "
                f"{response.text[:200]}"
            )

    def list_properties(self) -> List[LodgifyProperty]:
        """Fetch properties and their room types.

        Lodgify's response shape has varied between API versions, so this
        normalises defensively and simply returns less detail rather than
        failing if a field is missing -- the setup wizard falls back to manual
        ID entry when this comes back empty.
        """
        response = self._request("GET", "/v2/properties", params={"includeCount": "false"})
        if not response.ok:
            raise LodgifyError(
                f"Could not list properties (HTTP {response.status_code}): "
                f"{response.text[:200]}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise LodgifyError("Lodgify returned a non-JSON property list.") from exc

        # Either a bare list or an envelope with the list under "items"/"data".
        if isinstance(payload, dict):
            items = payload.get("items") or payload.get("data") or []
        else:
            items = payload
        if not isinstance(items, list):
            return []

        properties: List[LodgifyProperty] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            property_id = item.get("id") or item.get("property_id")
            if property_id is None:
                continue

            raw_rooms = item.get("rooms") or item.get("room_types") or []
            room_types = [
                LodgifyRoomType(
                    room_type_id=int(room["id"]),
                    name=str(room.get("name") or f"Room {room['id']}"),
                )
                for room in raw_rooms
                if isinstance(room, dict) and room.get("id") is not None
            ]

            properties.append(
                LodgifyProperty(
                    property_id=int(property_id),
                    name=str(item.get("name") or f"Property {property_id}"),
                    room_types=room_types,
                )
            )

        return properties

    def build_booking_payload(
        self,
        booking: Booking,
        commission_percent: Decimal,
        currency_code: str = "USD",
    ) -> Dict[str, Any]:
        """Build the reservation payload. Separated out so it can be tested."""
        if booking.total_amount is None:
            raise LodgifyError(
                f"Booking {booking.booking_number} has no total amount."
            )
        if booking.arrival is None or booking.departure is None:
            raise LodgifyError(
                f"Booking {booking.booking_number} is missing check-in or check-out."
            )

        net_total = apply_commission(booking.total_amount, commission_percent)

        return {
            "rooms": [
                {
                    "guest_breakdown": {
                        "adults": booking.adults,
                        "children": booking.children,
                        "pets": booking.pets,
                    },
                    "room_type_id": booking.room_type_id,
                }
            ],
            "guest": {
                "guest_name": {
                    "first_name": booking.guest_first_name,
                    "last_name": booking.guest_last_name,
                },
                "email": booking.email,
                "phone": booking.phone or "",
                "locale": "en",
                "street_address1": "",
                "city": "",
                "postal_code": "",
            },
            "source_text": f"Hipcamp-{booking.booking_number}",
            "arrival": booking.arrival.isoformat(),
            "departure": booking.departure.isoformat(),
            "property_id": booking.property_id,
            "status": "Booked",
            "bookability": "InstantBooking",
            "total": float(net_total),
            "currency_code": currency_code,
        }

    def create_booking(
        self,
        booking: Booking,
        commission_percent: Decimal,
        currency_code: str = "USD",
    ) -> str:
        """Create a reservation and return its Lodgify booking ID."""
        payload = self.build_booking_payload(
            booking, commission_percent, currency_code
        )

        response = self._request("POST", "/v1/reservation/booking", json=payload)
        if response.status_code not in (200, 201):
            raise LodgifyError(
                f"Lodgify refused booking {booking.booking_number} "
                f"(HTTP {response.status_code}): {response.text[:300]}"
            )

        booking_id = response.text.strip().strip('"')
        if not booking_id:
            raise LodgifyError(
                f"Lodgify accepted booking {booking.booking_number} but returned "
                f"no booking ID."
            )
        return booking_id

    def add_note(self, lodgify_booking_id: str, note: str) -> bool:
        """Attach a note to a reservation.

        Returns False rather than raising: the reservation already exists at
        this point, and losing the note is not worth failing the run over.
        """
        try:
            response = self._request(
                "PUT",
                f"/v1/reservation/booking/{lodgify_booking_id}",
                json={"note": note},
            )
        except LodgifyError as exc:
            logger.warning("Could not add note to booking %s: %s", lodgify_booking_id, exc)
            return False

        if not response.ok:
            logger.warning(
                "Could not add note to booking %s (HTTP %s)",
                lodgify_booking_id, response.status_code,
            )
            return False
        return True
