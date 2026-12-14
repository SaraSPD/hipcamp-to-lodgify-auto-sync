"""Configuration loading and validation.

Bad configuration is the most common first-run failure, so the error messages
are part of the contract here, not just the happy path.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from conftest import make_config

from hipcamp_lodgify_sync.config import ConfigError, load_config

ENV_KEYS = ("LODGIFY_API_KEY", "IMAP_USER", "IMAP_PASSWORD")

VALID_CONFIG = {
    "imap_host": "imap.example.com",
    "imap_port": 993,
    "mailbox": "Hipcamp",
    "subject_filter": "New booking confirmation:",
    "lookback_days": 5,
    "commission_percent": 15,
    "currency_code": "usd",
    "properties": [
        {"hipcamp_listing": "Sunrise Airstream", "property_id": 1, "room_type_id": 2}
    ],
}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """python-dotenv will not override a variable already in the environment,
    so clear these before every test to keep runs independent."""
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def write_files(tmp_path, config_data=None, env_lines=None):
    env_path = tmp_path / ".env"
    config_path = tmp_path / "config.json"

    env_path.write_text(
        "\n".join(
            env_lines
            if env_lines is not None
            else [
                "LODGIFY_API_KEY=abc123",
                "IMAP_USER=host@example.com",
                "IMAP_PASSWORD=secret",
            ]
        ),
        encoding="utf-8",
    )
    config_path.write_text(
        json.dumps(VALID_CONFIG if config_data is None else config_data),
        encoding="utf-8",
    )
    return env_path, config_path


def test_loads_valid_configuration(tmp_path):
    env_path, config_path = write_files(tmp_path)
    config = load_config(env_path, config_path)

    assert config.lodgify_api_key == "abc123"
    assert config.mailbox == "Hipcamp"
    assert config.lookback_days == 5
    assert config.commission_percent == Decimal("15")
    assert config.currency_code == "USD"  # normalised
    assert len(config.properties) == 1


def test_missing_config_file_names_the_wizard(tmp_path):
    env_path, _ = write_files(tmp_path)
    with pytest.raises(ConfigError, match="setup_wizard.py"):
        load_config(env_path, tmp_path / "nope.json")


def test_missing_secret_is_reported_by_name(tmp_path):
    env_path, config_path = write_files(
        tmp_path, env_lines=["IMAP_USER=host@example.com", "IMAP_PASSWORD=secret"]
    )
    with pytest.raises(ConfigError, match="LODGIFY_API_KEY"):
        load_config(env_path, config_path)


def test_malformed_json_is_explained(tmp_path):
    env_path, config_path = write_files(tmp_path)
    config_path.write_text("{ not valid json", encoding="utf-8")

    with pytest.raises(ConfigError, match="not valid JSON"):
        load_config(env_path, config_path)


def test_empty_property_map_is_rejected(tmp_path):
    data = dict(VALID_CONFIG, properties=[])
    env_path, config_path = write_files(tmp_path, config_data=data)

    with pytest.raises(ConfigError, match="No properties configured"):
        load_config(env_path, config_path)


def test_property_with_non_numeric_id_is_rejected(tmp_path):
    data = dict(
        VALID_CONFIG,
        properties=[
            {"hipcamp_listing": "X", "property_id": "not-a-number", "room_type_id": 2}
        ],
    )
    env_path, config_path = write_files(tmp_path, config_data=data)

    with pytest.raises(ConfigError, match="whole numbers"):
        load_config(env_path, config_path)


def test_commission_given_as_a_fraction_is_rejected(tmp_path):
    """A user entering 0.15 for 15% would silently under-deduct; catching the
    out-of-range case is not possible, but 150 and negatives are."""
    data = dict(VALID_CONFIG, commission_percent=150)
    env_path, config_path = write_files(tmp_path, config_data=data)

    with pytest.raises(ConfigError, match="between 0 and 100"):
        load_config(env_path, config_path)


def test_defaults_fill_in_for_absent_optional_settings(tmp_path):
    data = {"properties": VALID_CONFIG["properties"]}
    env_path, config_path = write_files(tmp_path, config_data=data)

    config = load_config(env_path, config_path)
    assert config.imap_host == "imap.gmail.com"
    assert config.imap_port == 993
    assert config.mailbox == "INBOX"
    assert config.commission_percent == Decimal("0")


# -- Property matching -------------------------------------------------------

def test_find_property_is_case_insensitive():
    config = make_config()
    assert config.find_property("sunrise airstream by the bay") is not None


def test_find_property_returns_none_for_unknown_listing():
    config = make_config()
    assert config.find_property("Somewhere Else Entirely") is None


def test_find_property_handles_missing_listing_name():
    config = make_config()
    assert config.find_property(None) is None
    assert config.find_property("") is None
