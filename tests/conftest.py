"""Shared test fixtures.

All booking samples under ``fixtures/`` are written by hand with invented guest
details. Real confirmation emails contain guest names, addresses and phone
numbers, and must never be committed here.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

import pytest

# Allow `pytest` to run straight from a fresh clone, without installing.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from hipcamp_lodgify_sync.config import Config, PropertyMapping  # noqa: E402

FIXTURE_DIR = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    return (FIXTURE_DIR / name).read_text(encoding="utf-8")


def make_config(**overrides) -> Config:
    """Build a Config for tests, overriding individual fields as needed."""
    defaults = dict(
        lodgify_api_key="test-key",
        imap_user="host@example.com",
        imap_password="test-password",
        imap_host="imap.example.com",
        imap_port=993,
        mailbox="INBOX",
        subject_filter="New booking confirmation:",
        lookback_days=3,
        commission_percent=Decimal("15"),
        currency_code="USD",
        properties=(
            PropertyMapping("Sunrise Airstream", 100001, 200001),
            PropertyMapping("Redwood Meadow", 100002, 200002),
            # Deliberately overlaps with the entry above to exercise
            # longest-match resolution.
            PropertyMapping("Sunrise Airstream by the Bay", 100003, 200003),
        ),
    )
    defaults.update(overrides)
    return Config(**defaults)


@pytest.fixture
def config() -> Config:
    return make_config()
