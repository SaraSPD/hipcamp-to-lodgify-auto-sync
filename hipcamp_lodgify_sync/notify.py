"""Desktop notifications for background runs.

When the sync runs on a schedule there is no terminal to watch, so a banner is
the only way the user learns that something happened. Notifications are
best-effort by design: a failure to display one must never turn a successful
sync into a failed run.

macOS only (via ``osascript``). Everywhere else this degrades to a no-op and
the log file remains the record.
"""

from __future__ import annotations

import logging
import platform
import shutil
import subprocess

logger = logging.getLogger(__name__)

NOTIFY_TIMEOUT = 10  # seconds


def notifications_supported() -> bool:
    return platform.system() == "Darwin" and shutil.which("osascript") is not None


def _escape(text: str) -> str:
    """Escape a string for embedding in an AppleScript string literal."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


def send(title: str, message: str, subtitle: str = "") -> bool:
    """Display a desktop notification. Returns True if it was shown."""
    if not notifications_supported():
        logger.debug("Notifications unsupported on this platform; skipping.")
        return False

    script = (
        f'display notification "{_escape(message)}" '
        f'with title "{_escape(title)}"'
    )
    if subtitle:
        script += f' subtitle "{_escape(subtitle)}"'

    try:
        subprocess.run(
            ["osascript", "-e", script],
            check=True,
            capture_output=True,
            timeout=NOTIFY_TIMEOUT,
        )
        return True
    except (subprocess.SubprocessError, OSError) as exc:
        # Never propagate: the sync itself already succeeded or failed on its
        # own terms, and that outcome is what matters.
        logger.debug("Could not send notification: %s", exc)
        return False
