#!/usr/bin/env python3
"""Install, remove, or inspect the scheduled background sync (macOS launchd).

    python scripts/install_launchd.py install --interval 15
    python scripts/install_launchd.py status
    python scripts/install_launchd.py uninstall

launchd is macOS's scheduler; this is the equivalent of a cron job. Once
installed the sync runs on its own and the user never needs a terminal. The
setup wizard calls the same functions, so both routes behave identically.

The installed job file is the single source of truth for the schedule -- the
interval is read back from it rather than stored anywhere else, so the two can
never disagree.

IMPORTANT -- Full Disk Access: a scheduled job cannot read files under
~/Desktop, ~/Documents or ~/Downloads unless the program running it has been
granted Full Disk Access in System Settings. If the job silently does nothing,
that is almost always the cause. See the README's Troubleshooting section.
"""

from __future__ import annotations

import argparse
import os
import plistlib
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LABEL = "com.hipcamp-lodgify-sync.agent"
PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"

DEFAULT_INTERVAL_MINUTES = 15
MIN_INTERVAL_MINUTES = 5
MAX_INTERVAL_MINUTES = 1440  # once a day


def _python_executable() -> str:
    """Prefer the project's venv interpreter, since it has the dependencies."""
    venv_python = PROJECT_ROOT / ".venv" / "bin" / "python"
    return str(venv_python if venv_python.exists() else Path(sys.executable))


def build_plist(interval_minutes: int) -> dict:
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    return {
        "Label": LABEL,
        "ProgramArguments": [
            _python_executable(),
            str(PROJECT_ROOT / "run_pipeline.py"),
        ],
        "WorkingDirectory": str(PROJECT_ROOT),
        "StartInterval": interval_minutes * 60,
        "RunAtLoad": False,
        "StandardOutPath": str(log_dir / "launchd.out.log"),
        "StandardErrorPath": str(log_dir / "launchd.err.log"),
        # launchd starts jobs with a minimal environment; osascript (used for
        # notifications) and the SSL trust store both behave better with a
        # sane PATH.
        "EnvironmentVariables": {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin"},
    }


def _run(cmd: list) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _bootout() -> None:
    """Unload the job if loaded, tolerating either launchctl generation."""
    if _run(["launchctl", "bootout", f"{_domain()}/{LABEL}"]).returncode != 0:
        _run(["launchctl", "unload", str(PLIST_PATH)])


def _bootstrap() -> Tuple[bool, str]:
    result = _run(["launchctl", "bootstrap", _domain(), str(PLIST_PATH)])
    if result.returncode == 0:
        return True, ""

    fallback = _run(["launchctl", "load", "-w", str(PLIST_PATH)])
    if fallback.returncode == 0:
        return True, ""

    return False, (result.stderr or fallback.stderr or "launchctl refused to load the job").strip()


# ---------------------------------------------------------------------------
# Public API -- also used by the setup wizard
# ---------------------------------------------------------------------------

def supported() -> bool:
    return sys.platform == "darwin"


def is_loaded() -> bool:
    return _run(["launchctl", "list", LABEL]).returncode == 0


def installed_interval() -> Optional[int]:
    """Minutes between runs according to the installed job, or None."""
    if not PLIST_PATH.exists():
        return None
    try:
        with PLIST_PATH.open("rb") as handle:
            data = plistlib.load(handle)
    except (OSError, plistlib.InvalidFileException):
        return None

    seconds = data.get("StartInterval")
    if not isinstance(seconds, int) or seconds <= 0:
        return None
    return max(1, seconds // 60)


def schedule_status() -> dict:
    """Everything the wizard needs to describe the current schedule."""
    interval = installed_interval()
    return {
        "supported": supported(),
        "installed": interval is not None,
        "loaded": is_loaded() if interval is not None else False,
        "interval_minutes": interval,
        "plist_path": str(PLIST_PATH),
    }


def install_agent(interval_minutes: int) -> Tuple[bool, str]:
    """Install or replace the scheduled job. Returns (ok, message)."""
    if not supported():
        return False, "Automatic scheduling is macOS-only. On Linux, use cron (see the README)."

    if not MIN_INTERVAL_MINUTES <= interval_minutes <= MAX_INTERVAL_MINUTES:
        return False, (
            f"Choose an interval between {MIN_INTERVAL_MINUTES} minutes and "
            f"{MAX_INTERVAL_MINUTES} minutes (24 hours)."
        )

    try:
        PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
        _bootout()  # Replace any previous version of the job.
        with PLIST_PATH.open("wb") as handle:
            plistlib.dump(build_plist(interval_minutes), handle)
    except OSError as exc:
        return False, f"Could not write the job file: {exc}"

    ok, error = _bootstrap()
    if not ok:
        return False, f"macOS refused to start the scheduled job: {error}"

    return True, f"Scheduled. The sync will run every {interval_minutes} minutes."


def uninstall_agent() -> Tuple[bool, str]:
    """Remove the scheduled job. Returns (ok, message)."""
    if not PLIST_PATH.exists():
        return True, "There was no scheduled job to remove."

    _bootout()
    try:
        PLIST_PATH.unlink()
    except OSError as exc:
        return False, f"Could not remove the job file: {exc}"

    return True, "Automatic syncing is off. Your settings and logs were kept."


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def _cli_install(interval: int) -> int:
    ok, message = install_agent(interval)
    print(message)
    if ok:
        print(f"  Job:  {PLIST_PATH}")
        print(f"  Logs: {PROJECT_ROOT / 'logs' / 'sync.log'}")
        print()
        print("If nothing appears in the log, grant Full Disk Access to the program")
        print("running the job (System Settings -> Privacy & Security -> Full Disk Access).")
    return 0 if ok else 1


def _cli_status() -> int:
    status = schedule_status()
    if not status["installed"]:
        print("Not installed. Run: python scripts/install_launchd.py install")
        return 0

    print(f"Job file: {status['plist_path']}")
    print(f"Interval: every {status['interval_minutes']} minutes")
    print("Status:   " + ("loaded and active" if status["loaded"] else "installed but not loaded"))
    if not status["loaded"]:
        print("Re-run `install` to load it.")
    return 0


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Manage the scheduled Hipcamp sync.")
    sub = parser.add_subparsers(dest="command", required=True)

    install_cmd = sub.add_parser("install", help="Install/replace the scheduled sync.")
    install_cmd.add_argument(
        "--interval", type=int, default=DEFAULT_INTERVAL_MINUTES,
        help=f"Minutes between runs (default: {DEFAULT_INTERVAL_MINUTES}).",
    )
    sub.add_parser("uninstall", help="Remove the scheduled sync.")
    sub.add_parser("status", help="Show whether the scheduled sync is installed.")

    args = parser.parse_args(argv)

    if not supported():
        print("This installer is macOS-only. On Linux, use cron -- see the README.")
        return 1

    if args.command == "install":
        return _cli_install(args.interval)
    if args.command == "uninstall":
        ok, message = uninstall_agent()
        print(message)
        return 0 if ok else 1
    return _cli_status()


if __name__ == "__main__":
    sys.exit(main())
