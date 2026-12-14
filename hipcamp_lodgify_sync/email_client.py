"""IMAP access to booking-confirmation emails.

Provider-agnostic: IMAP is a standard protocol, so host, port and mailbox are
configuration rather than code. Gmail is the tested default; iCloud and
Fastmail are expected to work. Outlook / Microsoft 365 is *not* supported --
Exchange Online no longer allows basic-auth IMAP and requires OAuth2, which is
out of scope for a self-hosted tool.

Two details here matter more than they look:

* Messages are fetched with ``BODY.PEEK[]`` rather than ``RFC822``. A plain
  ``RFC822`` fetch implicitly sets the ``\\Seen`` flag, which would mark a
  booking as processed before we know whether Lodgify accepted it.
* UIDs are used rather than sequence numbers, because sequence numbers shift
  when other messages arrive mid-run.
"""

from __future__ import annotations

import email
import imaplib
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import Message
from typing import List, Optional

logger = logging.getLogger(__name__)

#: Common providers, offered as presets in the setup wizard.
PROVIDER_PRESETS = {
    "gmail": {"label": "Gmail", "host": "imap.gmail.com", "port": 993},
    "icloud": {"label": "iCloud", "host": "imap.mail.me.com", "port": 993},
    "fastmail": {"label": "Fastmail", "host": "imap.fastmail.com", "port": 993},
    "yahoo": {"label": "Yahoo", "host": "imap.mail.yahoo.com", "port": 993},
}


class EmailError(Exception):
    """Raised when the mailbox cannot be reached or read."""


@dataclass
class FetchedEmail:
    uid: str
    subject: str
    body: str


def _decode_part(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        # Unknown charset advertised by the sender.
        return payload.decode("utf-8", errors="replace")


def _html_to_text(html: str) -> str:
    """Crude HTML-to-text fallback for emails with no plain-text part."""
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = (
        text.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&#36;", "$")
        .replace("&quot;", '"')
    )
    # Collapse runs of blank lines but keep line structure, which the parser
    # relies on to isolate one field per line.
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def extract_body(msg: Message) -> str:
    """Return the most useful text representation of a message."""
    if not msg.is_multipart():
        body = _decode_part(msg)
        if msg.get_content_type() == "text/html":
            return _html_to_text(body)
        return body

    html_fallback = ""
    for part in msg.walk():
        if part.get_content_maintype() == "multipart":
            continue
        disposition = str(part.get("Content-Disposition") or "")
        if "attachment" in disposition.lower():
            continue

        content_type = part.get_content_type()
        if content_type == "text/plain":
            return _decode_part(part)
        if content_type == "text/html" and not html_fallback:
            html_fallback = _decode_part(part)

    return _html_to_text(html_fallback) if html_fallback else ""


def _quote(value: str) -> str:
    """Quote a string for an IMAP command."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class EmailClient:
    """Minimal IMAP client scoped to what this pipeline needs.

    Usable as a context manager::

        with EmailClient(host, port, user, password) as client:
            for message in client.fetch_booking_emails("New booking", 3):
                ...
    """

    def __init__(self, host: str, port: int, user: str, password: str) -> None:
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self._conn: Optional[imaplib.IMAP4_SSL] = None

    # -- connection lifecycle ------------------------------------------------

    def connect(self) -> None:
        try:
            self._conn = imaplib.IMAP4_SSL(self.host, self.port)
        except OSError as exc:
            raise EmailError(
                f"Could not reach {self.host}:{self.port} -- {exc}. "
                f"Check the host and port, and that you are online."
            ) from exc

        try:
            self._conn.login(self.user, self.password)
        except imaplib.IMAP4.error as exc:
            raise EmailError(
                f"Login failed for {self.user}. Most often this means an app-specific "
                f"password is required: a regular account password will be rejected. "
                f"(Server said: {exc})"
            ) from exc

    def close(self) -> None:
        if self._conn is None:
            return
        try:
            self._conn.logout()
        except (imaplib.IMAP4.error, OSError):
            pass  # Nothing useful to do if teardown fails.
        finally:
            self._conn = None

    def __enter__(self) -> "EmailClient":
        self.connect()
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    @property
    def conn(self) -> imaplib.IMAP4_SSL:
        if self._conn is None:
            raise EmailError("Not connected -- call connect() first.")
        return self._conn

    # -- operations ----------------------------------------------------------

    def list_mailboxes(self) -> List[str]:
        """Return the mailbox/label names available on the account.

        Used by the setup wizard so the user picks their label from a list
        instead of typing it and risking a typo.
        """
        status, data = self.conn.list()
        if status != "OK":
            raise EmailError("Could not list mailboxes on this account.")

        names = []
        for raw in data or []:
            if not raw:
                continue
            line = raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw)
            # Format: (\HasNoChildren) "/" "INBOX"
            match = re.match(r'^\([^)]*\)\s+"?[^"]*"?\s+(.*)$', line)
            if not match:
                continue
            name = match.group(1).strip().strip('"')
            if name:
                names.append(name)
        return names

    def select_mailbox(self, mailbox: str) -> None:
        status, _ = self.conn.select(_quote(mailbox), readonly=False)
        if status != "OK":
            available = ", ".join(self.list_mailboxes()) or "none found"
            raise EmailError(
                f"Mailbox {mailbox!r} not found on this account.\n"
                f"Available mailboxes: {available}"
            )

    def fetch_booking_emails(
        self,
        subject_filter: str,
        lookback_days: int,
        unseen_only: bool = True,
    ) -> List[FetchedEmail]:
        """Fetch candidate booking emails without marking them read."""
        since = (datetime.now() - timedelta(days=lookback_days)).strftime("%d-%b-%Y")

        criteria = ["SINCE", since, "SUBJECT", _quote(subject_filter)]
        if unseen_only:
            criteria.insert(0, "UNSEEN")

        status, data = self.conn.uid("SEARCH", None, *criteria)
        if status != "OK":
            raise EmailError(f"Mailbox search failed: {data!r}")

        uids = (data[0] or b"").split()
        logger.info(
            "Found %d matching message(s) since %s in %r",
            len(uids), since, subject_filter,
        )

        messages: List[FetchedEmail] = []
        for uid in uids:
            uid_str = uid.decode()
            # BODY.PEEK[] deliberately avoids setting the \Seen flag.
            status, payload = self.conn.uid("FETCH", uid_str, "(BODY.PEEK[])")
            if status != "OK" or not payload or not isinstance(payload[0], tuple):
                logger.warning("Could not fetch message UID %s; skipping.", uid_str)
                continue

            msg = email.message_from_bytes(payload[0][1])
            messages.append(
                FetchedEmail(
                    uid=uid_str,
                    subject=str(msg.get("Subject") or ""),
                    body=extract_body(msg),
                )
            )

        return messages

    def mark_read(self, uid: str) -> None:
        """Flag a message as seen.

        Called only after a booking has been successfully created, so that a
        failed run leaves the email unread and eligible for the next attempt.
        """
        status, _ = self.conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
        if status != "OK":
            logger.warning(
                "Could not mark UID %s as read; it may be reprocessed next run "
                "(the duplicate ledger will catch it).", uid,
            )
