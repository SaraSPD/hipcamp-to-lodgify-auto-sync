"""Email body extraction.

Network behaviour is not tested here -- it needs a live mailbox and belongs in
the manual verification steps in the README. What is tested is the part that
silently corrupts data when it goes wrong: turning a message into text.
"""

from __future__ import annotations

from email.message import EmailMessage

from hipcamp_lodgify_sync.email_client import extract_body


def test_plain_text_message():
    msg = EmailMessage()
    msg.set_content("Booking number: 123")

    assert "Booking number: 123" in extract_body(msg)


def test_prefers_plain_text_over_html():
    msg = EmailMessage()
    msg.set_content("PLAIN VERSION")
    msg.add_alternative("<p>HTML VERSION</p>", subtype="html")

    body = extract_body(msg)
    assert "PLAIN VERSION" in body
    assert "HTML VERSION" not in body


def test_falls_back_to_html_when_no_plain_part():
    """Some senders ship HTML only; without this the parser would see nothing."""
    msg = EmailMessage()
    msg.set_content("<p>Booking number: 123</p><p>Total amount: $95</p>", subtype="html")

    body = extract_body(msg)
    assert "Booking number: 123" in body
    assert "Total amount: $95" in body
    assert "<p>" not in body


def test_html_entities_are_decoded():
    msg = EmailMessage()
    msg.set_content("<p>Guest name:&nbsp;Ada &amp; Grace</p>", subtype="html")

    body = extract_body(msg)
    assert "Ada & Grace" in body
    assert "&nbsp;" not in body


def test_html_line_structure_is_preserved():
    """The parser matches one field per line, so <br> must become a newline."""
    msg = EmailMessage()
    msg.set_content(
        "<div>Booking number: 123<br>Guest name: Ada Lovelace</div>", subtype="html"
    )

    lines = [line.strip() for line in extract_body(msg).splitlines() if line.strip()]
    assert any(line.startswith("Booking number:") for line in lines)
    assert any(line.startswith("Guest name:") for line in lines)


def test_script_and_style_contents_are_dropped():
    msg = EmailMessage()
    msg.set_content(
        "<style>.x{color:red}</style><script>var x=1;</script><p>Booking number: 123</p>",
        subtype="html",
    )

    body = extract_body(msg)
    assert "color:red" not in body
    assert "var x" not in body
    assert "Booking number: 123" in body


def test_attachments_are_ignored():
    msg = EmailMessage()
    msg.set_content("Booking number: 123")
    msg.add_attachment(b"not text", maintype="application", subtype="pdf", filename="x.pdf")

    assert "Booking number: 123" in extract_body(msg)
