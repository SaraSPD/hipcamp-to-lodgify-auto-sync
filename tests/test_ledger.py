"""Duplicate-protection ledger."""

from __future__ import annotations

import json

from hipcamp_lodgify_sync.ledger import Ledger, load_last_run, save_last_run


def test_records_and_recalls_a_booking(tmp_path):
    path = tmp_path / "ledger.json"
    ledger = Ledger(path)

    assert not ledger.already_processed("123")
    ledger.record("123", "LODG-1", "Ada Lovelace")

    assert ledger.already_processed("123")
    assert ledger.get("123")["lodgify_booking_id"] == "LODG-1"
    assert "synced_at" in ledger.get("123")


def test_survives_a_restart(tmp_path):
    path = tmp_path / "ledger.json"
    Ledger(path).record("123", "LODG-1")

    assert Ledger(path).already_processed("123")


def test_corrupt_ledger_is_treated_as_empty(tmp_path):
    """A damaged ledger should not stop the sync -- worst case is a duplicate
    that the user can spot, rather than a pipeline that refuses to run."""
    path = tmp_path / "ledger.json"
    path.write_text("{ this is not json", encoding="utf-8")

    ledger = Ledger(path)
    assert len(ledger) == 0
    ledger.record("123", "LODG-1")
    assert ledger.already_processed("123")


def test_missing_directory_is_created(tmp_path):
    path = tmp_path / "nested" / "deeper" / "ledger.json"
    Ledger(path).record("123", "LODG-1")

    assert path.exists()
    assert json.loads(path.read_text(encoding="utf-8"))["123"]["lodgify_booking_id"] == "LODG-1"


def test_last_run_round_trips(tmp_path):
    path = tmp_path / "last_run.json"
    save_last_run({"headline": "1 booking created", "created": 1}, path)

    data = load_last_run(path)
    assert data["headline"] == "1 booking created"
    assert "finished_at" in data


def test_last_run_absent_returns_none(tmp_path):
    assert load_last_run(tmp_path / "nothing.json") is None
