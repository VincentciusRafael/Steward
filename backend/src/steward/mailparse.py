"""Parse a raw .eml into a ParsedMail containing only visible text."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime

from .mailauth import parse_authentication_results
from .models import ParsedMail
from .sanitizer import (html_to_visible, injection_phrases, normalize_text,
                        strip_zero_width)


def _addr(header: object) -> tuple[str, str]:
    name, addr = parseaddr(str(header or ""))
    return name.strip(), addr.strip().lower()


def parse_mail(raw: bytes) -> ParsedMail:
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    plain: list[str] = []
    html: list[str] = []
    ics: list[str] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        try:
            content = part.get_content()
        except Exception:
            continue
        if not isinstance(content, str):
            continue
        if ctype == "text/plain" and part.get_content_disposition() != "attachment":
            plain.append(content)
        elif ctype == "text/html" and part.get_content_disposition() != "attachment":
            html.append(content)
        elif ctype == "text/calendar":
            ics.append(content)

    hidden: list[dict] = []
    html_visible: list[str] = []
    for h in html:
        vis, hid = html_to_visible(h)
        html_visible.append(vis)
        hidden.extend(hid)

    # An empty text/plain part must not mask a real HTML body.
    plain_text = "\n\n".join(p for p in plain if p.strip())
    visible = plain_text if plain_text else "\n\n".join(html_visible)
    visible, zw = strip_zero_width(visible)
    if zw:
        hidden.append({"kind": "zero_width_chars", "text": f"{zw} invisible characters removed"})
    visible = normalize_text(visible)

    from_name, from_addr = _addr(msg["From"])
    _, reply_to = _addr(msg["Reply-To"])
    try:
        date = parsedate_to_datetime(str(msg["Date"]))
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
    except Exception:
        date = datetime.now(timezone.utc)
    message_id = str(msg["Message-ID"] or "").strip() or "sha256:" + hashlib.sha256(raw).hexdigest()[:24]
    subject = normalize_text(str(msg["Subject"] or ""))[:200]

    return ParsedMail(
        message_id=message_id, from_name=from_name, from_addr=from_addr, reply_to=reply_to,
        subject=subject, date=date, visible_text=visible, hidden=hidden, ics_parts=ics,
        is_list_mail=bool(msg["List-Unsubscribe"]),
        injection_phrases=injection_phrases(visible),
        auth_results=parse_authentication_results(str(msg["Authentication-Results"] or "")),
    )
