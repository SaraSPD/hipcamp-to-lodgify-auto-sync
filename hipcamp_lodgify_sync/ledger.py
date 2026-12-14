"""Record of which bookings have already been synced.

Marking an email read is not sufficient protection against duplicates: a flag
can be cleared by hand, an email can be re-delivered, and a run can be
interrupted between creating the reservation and setting the flag. This ledger
is the authoritative answer to "have we already created this one?".

Stored as JSON under ``state/`` (gitignored) rather than in a database -- the
volume is a handful of bookings a day, and a human-readable file the user can
inspect or edit is worth more here than a schema.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from .config import PROJECT_ROOT

logger = logging.getLogger(__name__)

STATE_DIR = PROJECT_ROOT / "state"
LEDGER_PATH = STATE_DIR / "processed_bookings.json"
LAST_RUN_PATH = STATE_DIR / "last_run.json"


def _write_json_atomic(path: Path, data: Any) -> None:
    """Write JSON via a temp file + rename, so an interrupted write cannot
    truncate an existing ledger."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # noqa justified: delete=False is required so the file survives close()
    # and can be os.replace()d into position; it is still closed via `with` below.
    handle = tempfile.NamedTemporaryFile(  # noqa: SIM115
        "w", dir=str(path.parent), prefix=path.name, suffix=".tmp",
        delete=False, encoding="utf-8",
    )
    try:
        with handle as tmp:
            json.dump(data, tmp, indent=2, sort_keys=True)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(handle.name, path)
    except Exception:
        Path(handle.name).unlink(missing_ok=True)
        raise


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with path.open(encoding="utf-8") as fh:
            return json.load(fh)
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("Could not read %s (%s); treating as empty.", path, exc)
        return default


class Ledger:
    """Tracks Hipcamp booking numbers that have been synced to Lodgify."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or LEDGER_PATH
        raw = _read_json(self.path, {})
        self._entries: Dict[str, Dict[str, Any]] = raw if isinstance(raw, dict) else {}

    def __contains__(self, booking_number: str) -> bool:
        return booking_number in self._entries

    def already_processed(self, booking_number: str) -> bool:
        return booking_number in self._entries

    def get(self, booking_number: str) -> Optional[Dict[str, Any]]:
        return self._entries.get(booking_number)

    def record(self, booking_number: str, lodgify_booking_id: str, guest: str = "") -> None:
        self._entries[booking_number] = {
            "lodgify_booking_id": lodgify_booking_id,
            "guest": guest,
            "synced_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        _write_json_atomic(self.path, self._entries)

    def __len__(self) -> int:
        return len(self._entries)


def save_last_run(summary: Dict[str, Any], path: Optional[Path] = None) -> None:
    """Persist a run summary so ``--summary`` can report it later."""
    payload = dict(summary)
    payload["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        _write_json_atomic(path or LAST_RUN_PATH, payload)
    except OSError as exc:
        logger.warning("Could not save run summary: %s", exc)


def load_last_run(path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    data = _read_json(path or LAST_RUN_PATH, None)
    return data if isinstance(data, dict) else None
