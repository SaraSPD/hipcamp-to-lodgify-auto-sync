#!/usr/bin/env python3
"""One-time setup wizard.

Run this once, fill in the form that opens in your browser, and the pipeline is
configured:

    python setup_wizard.py

It binds to 127.0.0.1 only -- nothing is exposed to your network, and no
credentials leave your machine. Everything is written to `.env` and
`config.json` in this folder, both of which are gitignored.

This is the only part of the project that is a server, and it is only alive
while you are using it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Tuple

from flask import Flask, jsonify, render_template, request

from hipcamp_lodgify_sync.config import CONFIG_PATH, ENV_PATH
from hipcamp_lodgify_sync.email_client import PROVIDER_PRESETS, EmailClient, EmailError
from hipcamp_lodgify_sync.lodgify import LodgifyClient, LodgifyError

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
import install_launchd  # noqa: E402  (path set up immediately above)

app = Flask(
    __name__,
    template_folder="wizard/templates",
    static_folder="wizard/static",
)

DEFAULT_PORT = 5001


# ---------------------------------------------------------------------------
# Reading and writing configuration
# ---------------------------------------------------------------------------

def load_existing() -> Dict[str, Any]:
    """Pre-fill the form when re-running the wizard.

    Secrets are deliberately never sent back to the browser -- the form shows
    whether one is already saved, not what it is.
    """
    existing: Dict[str, Any] = {"has_api_key": False, "has_password": False}

    if CONFIG_PATH.exists():
        try:
            with CONFIG_PATH.open(encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                data.pop("_comment", None)
                existing.update(data)
        except (json.JSONDecodeError, OSError):
            pass

    if ENV_PATH.exists():
        try:
            text = ENV_PATH.read_text(encoding="utf-8")
        except OSError:
            text = ""
        for line in text.splitlines():
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip()
            if key == "LODGIFY_API_KEY" and value:
                existing["has_api_key"] = True
            elif key == "IMAP_PASSWORD" and value:
                existing["has_password"] = True
            elif key == "IMAP_USER":
                existing["imap_user"] = value

    return existing


def _read_env_value(name: str) -> str:
    """Read a single value from the existing .env, if present."""
    if not ENV_PATH.exists():
        return ""
    try:
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name:
                return value.strip()
    except OSError:
        pass
    return ""


def write_env(api_key: str, imap_user: str, imap_password: str) -> None:
    content = f"""# Written by setup_wizard.py. Secrets -- never commit this file.

# Lodgify dashboard -> Settings -> Public API
LODGIFY_API_KEY={api_key}

# Mailbox that receives Hipcamp booking confirmations
IMAP_USER={imap_user}

# App-specific password, NOT your account password
IMAP_PASSWORD={imap_password}
"""
    ENV_PATH.write_text(content, encoding="utf-8")
    # Readable only by the owner: this file holds live credentials.
    os.chmod(ENV_PATH, 0o600)


def write_config(payload: Dict[str, Any]) -> None:
    config = {
        "_comment": (
            "Written by setup_wizard.py. Non-secret settings -- safe to share "
            "when asking for help."
        ),
        "imap_host": payload["imap_host"],
        "imap_port": int(payload["imap_port"]),
        "mailbox": payload["mailbox"],
        "subject_filter": payload["subject_filter"],
        "lookback_days": int(payload["lookback_days"]),
        "commission_percent": float(payload["commission_percent"]),
        "currency_code": payload.get("currency_code", "USD"),
        "properties": payload["properties"],
    }
    with CONFIG_PATH.open("w", encoding="utf-8") as fh:
        json.dump(config, fh, indent=2)
        fh.write("\n")


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def _resolve_secret(submitted: str, env_name: str) -> str:
    """Use the submitted secret, or fall back to the stored one.

    Lets a user re-run the wizard to change settings without re-typing
    credentials they have already saved.
    """
    submitted = (submitted or "").strip()
    return submitted if submitted else _read_env_value(env_name)


def _validate_properties(raw: Any) -> Tuple[List[Dict[str, Any]], str]:
    if not isinstance(raw, list) or not raw:
        return [], "Add at least one property mapping."

    cleaned: List[Dict[str, Any]] = []
    for index, entry in enumerate(raw, start=1):
        if not isinstance(entry, dict):
            return [], f"Property row {index} is malformed."

        listing = str(entry.get("hipcamp_listing", "")).strip()
        if not listing:
            return [], f"Property row {index}: the Hipcamp listing name is required."

        try:
            property_id = int(entry["property_id"])
            room_type_id = int(entry["room_type_id"])
        except (KeyError, TypeError, ValueError):
            return [], (
                f"Property row {index}: property ID and room type ID must both "
                f"be whole numbers."
            )

        cleaned.append(
            {
                "hipcamp_listing": listing,
                "property_id": property_id,
                "room_type_id": room_type_id,
            }
        )
    return cleaned, ""


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/")
def index():
    return render_template(
        "index.html",
        existing=load_existing(),
        providers=PROVIDER_PRESETS,
        schedule=install_launchd.schedule_status(),
        default_interval=install_launchd.DEFAULT_INTERVAL_MINUTES,
    )


@app.post("/api/test-lodgify")
def test_lodgify():
    """Verify the Lodgify key and, if possible, return the user's properties."""
    data = request.get_json(silent=True) or {}
    api_key = _resolve_secret(data.get("api_key", ""), "LODGIFY_API_KEY")

    if not api_key:
        return jsonify(ok=False, message="Enter your Lodgify API key first.")

    try:
        with LodgifyClient(api_key) as client:
            client.verify_credentials()
            properties = client.list_properties()
    except LodgifyError as exc:
        return jsonify(ok=False, message=str(exc))

    return jsonify(
        ok=True,
        message=(
            f"Connected to Lodgify and found {len(properties)} propert"
            f"{'y' if len(properties) == 1 else 'ies'}."
            if properties
            else "Connected to Lodgify, but no properties were returned. "
                 "You can still enter IDs manually below."
        ),
        properties=[
            {
                "property_id": p.property_id,
                "name": p.name,
                "room_types": [
                    {"room_type_id": r.room_type_id, "name": r.name} for r in p.room_types
                ],
            }
            for p in properties
        ],
    )


@app.post("/api/test-email")
def test_email():
    """Verify the mailbox login and return the available folders/labels."""
    data = request.get_json(silent=True) or {}
    host = (data.get("imap_host") or "").strip()
    user = (data.get("imap_user") or "").strip()
    password = _resolve_secret(data.get("imap_password", ""), "IMAP_PASSWORD")

    try:
        port = int(data.get("imap_port") or 993)
    except (TypeError, ValueError):
        return jsonify(ok=False, message="Port must be a number (993 for most providers).")

    if not (host and user and password):
        return jsonify(ok=False, message="Enter the mail server, address and password first.")

    try:
        with EmailClient(host, port, user, password) as client:
            mailboxes = client.list_mailboxes()
    except EmailError as exc:
        return jsonify(ok=False, message=str(exc))

    return jsonify(
        ok=True,
        message=f"Signed in to {user} and found {len(mailboxes)} folder(s).",
        mailboxes=mailboxes,
    )


@app.post("/api/save")
def save():
    data = request.get_json(silent=True) or {}

    api_key = _resolve_secret(data.get("api_key", ""), "LODGIFY_API_KEY")
    imap_password = _resolve_secret(data.get("imap_password", ""), "IMAP_PASSWORD")
    imap_user = (data.get("imap_user") or "").strip()

    if not api_key:
        return jsonify(ok=False, message="A Lodgify API key is required.")
    if not imap_user or not imap_password:
        return jsonify(ok=False, message="A mailbox address and password are required.")

    properties, error = _validate_properties(data.get("properties"))
    if error:
        return jsonify(ok=False, message=error)

    try:
        payload = {
            "imap_host": (data.get("imap_host") or "imap.gmail.com").strip(),
            "imap_port": int(data.get("imap_port") or 993),
            "mailbox": (data.get("mailbox") or "INBOX").strip(),
            "subject_filter": (
                data.get("subject_filter") or "New booking confirmation:"
            ).strip(),
            "lookback_days": int(data.get("lookback_days") or 3),
            "commission_percent": float(data.get("commission_percent") or 0),
            "currency_code": (data.get("currency_code") or "USD").strip().upper(),
            "properties": properties,
        }
    except (TypeError, ValueError):
        return jsonify(ok=False, message="Check the numeric fields -- one of them isn't a number.")

    if not 0 <= payload["commission_percent"] < 100:
        return jsonify(ok=False, message="Commission must be between 0 and 100.")

    try:
        write_env(api_key, imap_user, imap_password)
        write_config(payload)
    except OSError as exc:
        return jsonify(ok=False, message=f"Could not write configuration: {exc}")

    return jsonify(
        ok=True,
        message="Saved.",
        env_path=str(ENV_PATH),
        config_path=str(CONFIG_PATH),
    )


@app.get("/api/schedule")
def schedule_status():
    """Report whether automatic syncing is currently set up."""
    return jsonify(ok=True, **install_launchd.schedule_status())


@app.post("/api/schedule/install")
def schedule_install():
    """Turn on automatic syncing at the chosen interval."""
    data = request.get_json(silent=True) or {}
    try:
        interval = int(data.get("interval_minutes"))
    except (TypeError, ValueError):
        return jsonify(ok=False, message="Choose how often the sync should run.")

    ok, message = install_launchd.install_agent(interval)
    return jsonify(ok=ok, message=message, **install_launchd.schedule_status())


@app.post("/api/schedule/uninstall")
def schedule_uninstall():
    """Turn automatic syncing off again."""
    ok, message = install_launchd.uninstall_agent()
    return jsonify(ok=ok, message=message, **install_launchd.schedule_status())


@app.post("/api/shutdown")
def shutdown():
    """Stop the wizard once the user is finished with it."""
    def _stop() -> None:
        os._exit(0)

    threading.Timer(0.5, _stop).start()
    return jsonify(ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Configure the Hipcamp -> Lodgify sync.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="Don't open a browser.")
    args = parser.parse_args(argv)

    url = f"http://127.0.0.1:{args.port}"
    print(f"Setup wizard running at {url}")
    print("Nothing is sent anywhere: this page runs entirely on your machine.")
    print("Press Ctrl+C when you're done.\n")

    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    # host is pinned to loopback so the wizard is never reachable from the network.
    app.run(host="127.0.0.1", port=args.port, debug=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
