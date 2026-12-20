"""Sandbox adapters: the local Maildir/outbox and the Steward database calendar.

They implement the same ports a real provider will, so the agent and its tests do not
change when Gmail/Graph/Google Calendar adapters are added.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid

from ..config import Config
from ..db.engine import Database
from ..db.models import CalendarEvent, ensure_utc, utcnow
from ..ics import atomic_write, occurrences
from .ports import (BusyBlock, CalendarEventData, InboundMail, OutboundMail,
                    ProviderError, SentMail)

ADDRESS = re.compile(r"^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+$")
_HEADER_BREAK = re.compile(r"[\r\n]+")


def _aware(value: datetime, field: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ProviderError(f"{field} must be a timezone-aware datetime")
    return value.astimezone(timezone.utc)


class SandboxMailSource:
    """Reads .eml files from the local sandbox inbox directory."""
    name = "sandbox"

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg

    def fetch(self, limit: int = 20) -> list[InboundMail]:
        out: list[InboundMail] = []
        for path in sorted(self.cfg.inbox.glob("*.eml"))[:max(0, int(limit))]:
            stat = path.stat()
            out.append(InboundMail(
                uid=path.name, raw=path.read_bytes(),
                received_at=datetime.fromtimestamp(stat.st_mtime, timezone.utc)))
        return out


class SandboxMailSender:
    """Writes approved replies to the local sandbox outbox as .eml files."""
    name = "sandbox"

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg

    def send(self, message: OutboundMail) -> SentMail:
        to = (message.to or "").strip().lower()
        if _HEADER_BREAK.search(to) or not ADDRESS.match(to):
            raise ProviderError("recipient must be one plain email address")
        subject = _HEADER_BREAK.sub(" ", message.subject or "")[:200]
        msg = EmailMessage()
        msg["From"] = self.cfg.owner_address
        msg["To"] = to
        msg["Subject"] = subject
        msg["Date"] = format_datetime(datetime.now(timezone.utc))
        msg["Message-ID"] = make_msgid(domain="agentware.test")
        if message.in_reply_to:
            msg["In-Reply-To"] = _HEADER_BREAK.sub("", message.in_reply_to)[:200]
        msg["Auto-Submitted"] = "auto-replied"
        msg.set_content(message.body or "")
        message_id = str(msg["Message-ID"])
        path = self.cfg.outbox / f"{uuid.uuid4().hex[:12]}-reply.eml"
        atomic_write(path, msg.as_string())
        return SentMail(message_id=message_id, to=to,
                        path=str(path.relative_to(self.cfg.home)))


def _row_to_event(row: CalendarEvent) -> dict:
    return {"uid": row.uid, "summary": row.summary, "status": row.status,
            "start": ensure_utc(row.start_at), "end": ensure_utc(row.end_at),
            "rrule": row.rrule,
            "exdates": [datetime.fromisoformat(x) for x in (row.exdates or [])],
            "rdates": [datetime.fromisoformat(x) for x in (row.rdates or [])]}


class SandboxCalendar:
    """Calendar adapter over Steward's own database calendar (with RRULE expansion)."""
    name = "sandbox"

    def __init__(self, db: Database) -> None:
        self.db = db

    def list_events(self, start: datetime, end: datetime) -> list[CalendarEventData]:
        lo, hi = _aware(start, "start"), _aware(end, "end")
        if hi <= lo:
            raise ProviderError("end must be after start")
        with self.db.session() as s:
            rows = s.query(CalendarEvent).all()
        out: list[CalendarEventData] = []
        for row in rows:
            try:
                blocks = occurrences(_row_to_event(row), lo, hi)
            except (ValueError, TypeError):
                continue          # an unreadable recurrence is skipped, never guessed
            out.extend(CalendarEventData(uid=row.uid, summary=row.summary, start=s_, end=e_,
                                         status=row.status, rrule=row.rrule)
                       for s_, e_ in blocks)
        return out

    def free_busy(self, start: datetime, end: datetime) -> list[BusyBlock]:
        return [BusyBlock(e.start, e.end, e.summary) for e in self.list_events(start, end)]

    def create_event(self, event: CalendarEventData) -> CalendarEventData:
        start, end = _aware(event.start, "start"), _aware(event.end, "end")
        if end <= start:
            raise ProviderError("event must end after it starts")
        uid = (event.uid or "").strip() or f"sandbox-{uuid.uuid4().hex[:12]}@steward.local"
        with self.db.write_lock, self.db.session() as s:
            s.add(CalendarEvent(
                id=uuid.uuid4().hex[:16], uid=uid, summary=(event.summary or "")[:300],
                status=(event.status or "TENTATIVE").upper(), start_at=start, end_at=end,
                rrule=event.rrule, exdates=[], rdates=[], source="sandbox",
                run_id=None, created_at=utcnow()))
        return CalendarEventData(uid=uid, summary=event.summary, start=start, end=end,
                                 status=(event.status or "TENTATIVE").upper(), rrule=event.rrule)

    def update_event(self, uid: str, **changes) -> CalendarEventData:
        allowed = {"summary", "start", "end", "status", "rrule"}
        unknown = set(changes) - allowed
        if unknown:
            raise ProviderError(f"cannot update {sorted(unknown)}")
        with self.db.write_lock, self.db.session() as s:
            row = s.query(CalendarEvent).filter_by(uid=uid).first()
            if row is None:
                raise ProviderError(f"calendar event {uid!r} not found")
            if "summary" in changes:
                row.summary = str(changes["summary"] or "")[:300]
            if "status" in changes:
                row.status = str(changes["status"] or "TENTATIVE").upper()
            if "rrule" in changes:
                row.rrule = changes["rrule"] or None
            if "start" in changes:
                row.start_at = _aware(changes["start"], "start")
            if "end" in changes:
                row.end_at = _aware(changes["end"], "end")
            start, end = ensure_utc(row.start_at), ensure_utc(row.end_at)
            if start is None or end is None or end <= start:
                raise ProviderError("event must end after it starts")
            return CalendarEventData(uid=row.uid, summary=row.summary, start=start,
                                     end=end, status=row.status, rrule=row.rrule)

    def delete_event(self, uid: str) -> bool:
        with self.db.write_lock, self.db.session() as s:
            row = s.query(CalendarEvent).filter_by(uid=uid).first()
            if row is None:
                return False
            s.delete(row)
            return True
