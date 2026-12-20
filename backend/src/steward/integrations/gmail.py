"""Gmail API adapter (OAuth 2.0): fetch inbound mail and send approved replies.

The adapter only performs provider I/O. Sanitization, sender verification,
policy checks and human approval all happen before a reply reaches it.
"""
from __future__ import annotations

import base64
import json
import urllib.parse
from datetime import datetime, timezone

from ..config import Config
from ..db.engine import Database
from . import http
from .mailbuild import build_reply
from .oauth_store import access_token
from .ports import InboundMail, OutboundMail, ProviderError, SentMail

BASE = "https://gmail.googleapis.com/gmail/v1/users/me"


def _decode_raw(value: str) -> bytes:
    try:
        padded = value + "=" * (-len(value) % 4)
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise ProviderError("Gmail returned an unreadable raw message") from None


class GmailMailSource:
    """Lists inbox messages and downloads their raw RFC822 source."""
    name = "gmail"

    def __init__(self, db: Database, cfg: Config, material: str,
                 account: str | None = None) -> None:
        self.db, self.cfg, self.material = db, cfg, material
        self.account = account

    def _headers(self) -> dict:
        token = access_token(self.db, self.cfg, self.material, "google", self.account)
        return {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    def fetch(self, limit: int = 20) -> list[InboundMail]:
        limit = max(1, min(100, int(limit)))
        query = urllib.parse.urlencode({"maxResults": limit, "q": "in:inbox"})
        data = http.request_json("GET", f"{BASE}/messages?{query}", headers=self._headers())
        out: list[InboundMail] = []
        for item in (data.get("messages") or [])[:limit]:
            uid = str(item.get("id") or "")
            if not uid:
                continue
            msg = http.request_json(
                "GET", f"{BASE}/messages/{urllib.parse.quote(uid)}?format=raw",
                headers=self._headers())
            raw = _decode_raw(str(msg.get("raw") or ""))
            if not raw.strip():
                continue
            try:
                millis = int(msg.get("internalDate") or 0)
            except (TypeError, ValueError):
                millis = 0
            received = (datetime.fromtimestamp(millis / 1000, timezone.utc)
                        if millis else datetime.now(timezone.utc))
            out.append(InboundMail(uid=uid, raw=raw, received_at=received, source="gmail"))
        return out


class GmailMailSender:
    """Sends an already-approved reply through the Gmail API."""
    name = "gmail"

    def __init__(self, db: Database, cfg: Config, material: str,
                 account: str | None = None) -> None:
        self.db, self.cfg, self.material = db, cfg, material
        self.account = account

    def _headers(self) -> dict:
        token = access_token(self.db, self.cfg, self.material, "google", self.account)
        return {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    def send(self, message: OutboundMail) -> SentMail:
        msg = build_reply(self.cfg, message)
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        data = http.request_json(
            "POST", f"{BASE}/messages/send", headers=self._headers(),
            json_body={"raw": raw})
        provider_id = str(data.get("id") or "")
        return SentMail(message_id=str(msg["Message-ID"]), to=str(msg["To"]),
                        path=f"gmail:{provider_id}" if provider_id else "gmail")


__all__ = ["GmailMailSource", "GmailMailSender"]
