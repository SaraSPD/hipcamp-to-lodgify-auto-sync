"""Lodgify client tests. No network access: the HTTP layer is mocked."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from hipcamp_lodgify_sync.lodgify import (
    LodgifyClient,
    LodgifyError,
    apply_commission,
)
from hipcamp_lodgify_sync.models import Booking


def make_booking(**overrides) -> Booking:
    defaults = dict(
        booking_number="84213771",
        guest_first_name="Ada",
        guest_last_name="Lovelace",
        email="ada@example.com",
        phone="+15550104477",
        arrival=date(2025, 3, 3),
        departure=date(2025, 3, 5),
        adults=2,
        children=1,
        pets=1,
        listing_name="Sunrise Airstream",
        extras="Firewood",
        total_amount=Decimal("412.50"),
        property_id=100003,
        room_type_id=200003,
    )
    defaults.update(overrides)
    return Booking(**defaults)


def fake_response(status_code=200, text="", json_data=None):
    response = MagicMock()
    response.status_code = status_code
    response.text = text
    response.ok = 200 <= status_code < 300
    response.json.return_value = json_data if json_data is not None else {}
    return response


# -- Commission arithmetic ---------------------------------------------------

@pytest.mark.parametrize(
    "gross,percent,expected",
    [
        ("1000.00", "15", "850.00"),
        ("412.50", "15", "350.63"),   # 350.625 rounds half up, not to even
        ("100.00", "0", "100.00"),
        ("99.99", "10", "89.99"),
        ("0.00", "15", "0.00"),
    ],
)
def test_apply_commission(gross, percent, expected):
    assert apply_commission(Decimal(gross), Decimal(percent)) == Decimal(expected)


def test_commission_uses_half_up_not_bankers_rounding():
    """Decimal's default rounding would give 0.12 here; money should give 0.13."""
    assert apply_commission(Decimal("0.25"), Decimal("50")) == Decimal("0.13")


# -- Payload construction ----------------------------------------------------

def test_payload_shape():
    client = LodgifyClient("key")
    payload = client.build_booking_payload(
        make_booking(), Decimal("15"), currency_code="USD"
    )

    assert payload["property_id"] == 100003
    assert payload["rooms"][0]["room_type_id"] == 200003
    assert payload["rooms"][0]["guest_breakdown"] == {"adults": 2, "children": 1, "pets": 1}
    assert payload["guest"]["guest_name"] == {"first_name": "Ada", "last_name": "Lovelace"}
    assert payload["arrival"] == "2025-03-03"
    assert payload["departure"] == "2025-03-05"
    assert payload["total"] == 350.63
    assert payload["source_text"] == "Hipcamp-84213771"
    assert payload["currency_code"] == "USD"


def test_payload_rejects_booking_without_total():
    client = LodgifyClient("key")
    with pytest.raises(LodgifyError, match="no total amount"):
        client.build_booking_payload(make_booking(total_amount=None), Decimal("0"))


def test_payload_rejects_booking_without_dates():
    client = LodgifyClient("key")
    with pytest.raises(LodgifyError, match="check-in or check-out"):
        client.build_booking_payload(make_booking(departure=None), Decimal("0"))


def test_empty_api_key_is_rejected_immediately():
    with pytest.raises(LodgifyError, match="API key is required"):
        LodgifyClient("")


# -- Requests ----------------------------------------------------------------

def test_create_booking_returns_id():
    client = LodgifyClient("key")
    with patch.object(client._session, "request", return_value=fake_response(201, '"12345"')):
        assert client.create_booking(make_booking(), Decimal("15")) == "12345"


def test_create_booking_raises_on_rejection():
    client = LodgifyClient("key")
    with patch.object(client._session, "request", return_value=fake_response(400, "bad request")):
        with pytest.raises(LodgifyError, match="refused booking"):
            client.create_booking(make_booking(), Decimal("15"))


def test_create_booking_raises_when_no_id_returned():
    client = LodgifyClient("key")
    with patch.object(client._session, "request", return_value=fake_response(201, "  ")):
        with pytest.raises(LodgifyError, match="no booking ID"):
            client.create_booking(make_booking(), Decimal("15"))


def test_server_errors_are_retried_then_give_up():
    client = LodgifyClient("key")
    with patch.object(client._session, "request", return_value=fake_response(503, "down")) as req:
        with patch("hipcamp_lodgify_sync.lodgify.time.sleep"):  # don't actually wait
            with pytest.raises(LodgifyError, match="after 3 attempts"):
                client.create_booking(make_booking(), Decimal("15"))
    assert req.call_count == 3


def test_client_errors_are_not_retried():
    """A 400 will fail identically on every attempt; retrying just delays the report."""
    client = LodgifyClient("key")
    with patch.object(client._session, "request", return_value=fake_response(400, "nope")) as req:
        with pytest.raises(LodgifyError):
            client.create_booking(make_booking(), Decimal("15"))
    assert req.call_count == 1


def test_requests_carry_a_timeout():
    """Without a timeout a hung connection would stall a scheduled run forever."""
    client = LodgifyClient("key")
    with patch.object(client._session, "request", return_value=fake_response(201, "1")) as req:
        client.create_booking(make_booking(), Decimal("15"))
    assert req.call_args.kwargs["timeout"] > 0


def test_invalid_key_reports_actionable_message():
    client = LodgifyClient("key")
    with patch.object(client._session, "request", return_value=fake_response(401, "unauthorized")):
        with pytest.raises(LodgifyError, match="Settings -> Public API"):
            client.verify_credentials()


def test_add_note_failure_does_not_raise():
    """The reservation already exists by then; losing the note is not fatal."""
    client = LodgifyClient("key")
    with patch.object(client._session, "request", return_value=fake_response(500, "err")):
        with patch("hipcamp_lodgify_sync.lodgify.time.sleep"):
            assert client.add_note("123", "a note") is False


# -- Property listing --------------------------------------------------------

def test_list_properties_normalises_envelope_shape():
    client = LodgifyClient("key")
    payload = {
        "items": [
            {
                "id": 1,
                "name": "Sunrise Airstream",
                "rooms": [{"id": 10, "name": "Airstream"}],
            }
        ]
    }
    with patch.object(client._session, "request", return_value=fake_response(200, json_data=payload)):
        properties = client.list_properties()

    assert len(properties) == 1
    assert properties[0].property_id == 1
    assert properties[0].room_types[0].room_type_id == 10


def test_list_properties_accepts_a_bare_list():
    client = LodgifyClient("key")
    payload = [{"id": 2, "name": "Meadow", "rooms": []}]
    with patch.object(client._session, "request", return_value=fake_response(200, json_data=payload)):
        properties = client.list_properties()

    assert properties[0].property_id == 2
    assert properties[0].room_types == []


def test_list_properties_tolerates_unexpected_shape():
    """An unfamiliar response degrades to manual ID entry in the wizard rather
    than breaking setup entirely."""
    client = LodgifyClient("key")
    with patch.object(client._session, "request", return_value=fake_response(200, json_data={"unexpected": True})):
        assert client.list_properties() == []
