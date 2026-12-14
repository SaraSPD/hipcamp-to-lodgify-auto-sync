"""Loading and validation of configuration.

Configuration is deliberately split in two:

* ``.env``       -- secrets (API key, mailbox password). Never share.
* ``config.json`` -- everything else. Safe to share when asking for help.

Both are gitignored; ``.env.example`` and ``config.example.json`` are the
committed templates.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_ROOT / ".env"
CONFIG_PATH = PROJECT_ROOT / "config.json"


class ConfigError(Exception):
    """Raised when configuration is missing or malformed.

    The message is written to be actionable for a non-technical user, since
    this is the most common failure on first run.
    """


@dataclass(frozen=True)
class PropertyMapping:
    """Maps a Hipcamp listing name onto a Lodgify property + room type."""

    hipcamp_listing: str
    property_id: int
    room_type_id: int


@dataclass(frozen=True)
class Config:
    lodgify_api_key: str
    imap_user: str
    imap_password: str

    imap_host: str
    imap_port: int
    mailbox: str

    subject_filter: str
    lookback_days: int

    commission_percent: Decimal
    currency_code: str

    properties: Tuple[PropertyMapping, ...]

    def find_property(self, listing_name: Optional[str]) -> Optional[PropertyMapping]:
        """Match an email's listing name to a configured property.

        Matching is case-insensitive and substring-based, because the listing
        line in the email often carries extra text around the name. When
        several mappings match, the longest one wins -- otherwise a listing
        named "Coast Airstream" would shadow "Coast Airstream - Sunrise".
        """
        if not listing_name:
            return None

        haystack = listing_name.casefold()
        matches = [p for p in self.properties if p.hipcamp_listing.casefold() in haystack]
        if not matches:
            return None
        return max(matches, key=lambda p: len(p.hipcamp_listing))


def _require_env(name: str) -> str:
    value = (os.getenv(name) or "").strip()
    if not value:
        raise ConfigError(
            f"Missing {name} in {ENV_PATH}.\n"
            f"Run `python setup_wizard.py` to set it up, or copy .env.example "
            f"to .env and fill it in by hand."
        )
    return value


def _read_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise ConfigError(
            f"No config file found at {path}.\n"
            f"Run `python setup_wizard.py` to create one, or copy "
            f"config.example.json to config.json and edit it."
        )
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"{path} is not valid JSON ({exc}).\n"
            f"A missing comma or a trailing comma is the usual cause."
        ) from exc

    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a JSON object at the top level.")
    return data


def _parse_properties(raw: Any) -> Tuple[PropertyMapping, ...]:
    if raw in (None, []):
        raise ConfigError(
            "No properties configured. At least one mapping from a Hipcamp "
            "listing name to a Lodgify property is required, otherwise every "
            "booking will be skipped."
        )
    if not isinstance(raw, list):
        raise ConfigError('"properties" must be a list of objects.')

    mappings: List[PropertyMapping] = []
    for index, entry in enumerate(raw):
        where = f'properties[{index}]'
        if not isinstance(entry, dict):
            raise ConfigError(f"{where} must be an object.")

        listing = str(entry.get("hipcamp_listing", "")).strip()
        if not listing:
            raise ConfigError(f'{where} is missing "hipcamp_listing".')

        try:
            property_id = int(entry["property_id"])
            room_type_id = int(entry["room_type_id"])
        except KeyError as exc:
            raise ConfigError(f"{where} is missing {exc}.") from exc
        except (TypeError, ValueError) as exc:
            raise ConfigError(
                f"{where}: property_id and room_type_id must be whole numbers."
            ) from exc

        mappings.append(PropertyMapping(listing, property_id, room_type_id))

    return tuple(mappings)


def _parse_commission(raw: Any) -> Decimal:
    try:
        value = Decimal(str(raw if raw is not None else 0))
    except (InvalidOperation, ValueError) as exc:
        raise ConfigError(f'"commission_percent" must be a number, got {raw!r}.') from exc

    if not 0 <= value < 100:
        raise ConfigError(
            f'"commission_percent" must be between 0 and 100, got {value}. '
            f"Use 15 for a 15% commission, not 0.15."
        )
    return value


def _parse_int(raw: Any, name: str, default: int, minimum: int = 1) -> int:
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f'"{name}" must be a whole number, got {raw!r}.') from exc
    if value < minimum:
        raise ConfigError(f'"{name}" must be at least {minimum}, got {value}.')
    return value


def load_config(
    env_path: Optional[Path] = None,
    config_path: Optional[Path] = None,
) -> Config:
    """Load and validate configuration, raising :class:`ConfigError` on problems."""
    env_path = env_path or ENV_PATH
    config_path = config_path or CONFIG_PATH

    load_dotenv(env_path)
    data = _read_json(config_path)

    return Config(
        lodgify_api_key=_require_env("LODGIFY_API_KEY"),
        imap_user=_require_env("IMAP_USER"),
        imap_password=_require_env("IMAP_PASSWORD"),
        imap_host=str(data.get("imap_host") or "imap.gmail.com").strip(),
        imap_port=_parse_int(data.get("imap_port"), "imap_port", default=993),
        mailbox=str(data.get("mailbox") or "INBOX").strip(),
        subject_filter=str(data.get("subject_filter") or "New booking confirmation:").strip(),
        lookback_days=_parse_int(data.get("lookback_days"), "lookback_days", default=3),
        commission_percent=_parse_commission(data.get("commission_percent")),
        currency_code=str(data.get("currency_code") or "USD").strip().upper(),
        properties=_parse_properties(data.get("properties")),
    )
