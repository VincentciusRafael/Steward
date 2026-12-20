"""Build a safe outbound reply message shared by the mail provider adapters."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid

from ..config import Config
from .ports import OutboundMail, ProviderError

ADDRESS = re.compile(r"^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+$")
_HEADER_BREAK = re.compile(r"[\r\n]+")


def clean_recipient(value: str | None) -> str:
    to = (value or "").strip().lower()
    if _HEADER_BREAK.search(to) or not ADDRESS.match(to):
        raise ProviderError("recipient must be one plain email address")
    return to


def clean_header(value: str | None, limit: int = 200) -> str:
    return _HEADER_BREAK.sub(" ", value or "")[:limit]


def build_reply(cfg: Config, message: OutboundMail) -> EmailMessage:
    """A validated, header-injection-safe reply message (never sent by itself)."""
    to = clean_recipient(message.to)
    msg = EmailMessage()
    msg["From"] = cfg.owner_address
    msg["To"] = to
    msg["Subject"] = clean_header(message.subject) or "(no subject)"
    msg["Date"] = format_datetime(datetime.now(timezone.utc))
    msg["Message-ID"] = make_msgid(domain="agentware.test")
    if message.in_reply_to:
        msg["In-Reply-To"] = clean_header(message.in_reply_to)
        msg["References"] = clean_header(message.in_reply_to)
    msg["Auto-Submitted"] = "auto-replied"
    msg.set_content(message.body or "")
    return msg


__all__ = ["ADDRESS", "clean_recipient", "clean_header", "build_reply"]
