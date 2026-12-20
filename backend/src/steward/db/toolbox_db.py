"""Database-backed Toolbox: same tool contract as the file toolbox, DB persistence."""
from __future__ import annotations

import base64
import uuid
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import format_datetime, make_msgid
from pathlib import Path

from sqlalchemy import select

from ..blob import BlobStorage
from ..config import Config
from ..ics import occurrences
from ..integrations.ports import CalendarEventData, OutboundMail
from ..templates import clean
from .engine import Database
from .models import (CalendarEvent, InboundMessage, Note, OutboxMessage, ReviewItem,
                     ensure_utc, utcnow)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


class DatabaseToolbox:
    """Every side effect is scoped to rows in the configured database."""

    def __init__(self, cfg: Config, db: Database, blob: BlobStorage | None = None,
                 integrations=None) -> None:
        self.cfg = cfg
        self.db = db
        self.blob = blob
        self.integrations = integrations

    def _external_calendar(self) -> bool:
        return bool(self.integrations) and self.integrations.calendar_provider != "sandbox"

    def _external_mail(self) -> bool:
        return bool(self.integrations) and self.integrations.mail_provider != "sandbox"

    # --- calendar --------------------------------------------------------
    def calendar_read(self, run_id: str, start_iso: str, end_iso: str) -> list[dict]:
        lo, hi = datetime.fromisoformat(start_iso), datetime.fromisoformat(end_iso)
        if lo.tzinfo is None or hi.tzinfo is None:
            raise ValueError("calendar_read requires timezone-aware ISO datetimes")
        if self._external_calendar():
            return [{"uid": e.uid, "summary": e.summary, "status": e.status,
                     "start": e.start.isoformat(), "end": e.end.isoformat()}
                    for e in self.integrations.calendar.list_events(lo, hi)]
        with self.db.session() as s:
            rows = s.scalars(select(CalendarEvent)).all()
        out: list[dict] = []
        bad: list[dict] = []
        for row in rows:
            try:
                start, end = ensure_utc(row.start_at), ensure_utc(row.end_at)
                if start is None or end is None or end <= start:
                    raise ValueError("event bounds invalid")
                exdates = [datetime.fromisoformat(x) for x in (row.exdates or [])]
                rdates = [datetime.fromisoformat(x) for x in (row.rdates or [])]
                ev = {"uid": row.uid, "summary": row.summary, "status": row.status,
                      "start": start, "end": end, "rrule": row.rrule,
                      "exdates": exdates, "rdates": rdates}
                blocks = occurrences(ev, lo, hi)
            except (ValueError, TypeError) as err:
                bad.append({"uid": row.uid, "summary": row.summary, "reason": str(err)[:120]})
                continue
            out.extend({"uid": row.uid, "summary": row.summary, "status": row.status,
                        "start": s_.isoformat(), "end": e_.isoformat()} for s_, e_ in blocks)
        out.extend({"uid": b["uid"], "summary": b["summary"], "status": "UNREADABLE",
                    "unreadable": True, "reason": b["reason"],
                    "start": lo.isoformat(), "end": hi.isoformat()} for b in bad)
        return out

    def calendar_book(self, run_id: str, start_iso: str, end_iso: str, summary: str,
                      status: str) -> dict:
        start, end = datetime.fromisoformat(start_iso), datetime.fromisoformat(end_iso)
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("calendar_book requires timezone-aware ISO datetimes")
        if end <= start:
            raise ValueError("event ends before it starts")
        uid = f"steward-{run_id}-{uuid.uuid4().hex[:6]}@agentware.test"
        external = None
        if self._external_calendar():
            external = self.integrations.calendar.create_event(CalendarEventData(
                uid=uid, summary=summary[:300], start=start.astimezone(timezone.utc),
                end=end.astimezone(timezone.utc),
                status=(status or "TENTATIVE").upper()))
            uid = external.uid or uid
        try:
            with self.db.write_lock, self.db.session() as s:
                s.add(CalendarEvent(
                    id=uuid.uuid4().hex[:16], uid=uid, summary=summary[:300],
                    status=(status or "TENTATIVE").upper(),
                    start_at=start.astimezone(timezone.utc),
                    end_at=end.astimezone(timezone.utc), rrule=None, exdates=[], rdates=[],
                    source=self.integrations.calendar_provider if external else "agent",
                    run_id=run_id, created_at=utcnow(),
                ))
        except Exception:
            if external is not None:
                try:
                    self.integrations.calendar.delete_event(uid)
                except Exception:  # noqa: BLE001 - best effort rollback of the remote event
                    pass
            raise
        return {"uid": uid}

    # --- actions ---------------------------------------------------------
    def reply_write(self, run_id: str, to: str, subject: str, body: str,
                    in_reply_to: str) -> dict:
        msg = EmailMessage()
        msg["From"] = self.cfg.owner_address
        msg["To"] = to
        msg["Subject"] = "Re: " + clean(subject, 120)
        msg["Date"] = format_datetime(datetime.now(timezone.utc))
        msg["Message-ID"] = make_msgid(domain="agentware.test")
        msg["In-Reply-To"] = in_reply_to.strip()[:200].replace("\n", "").replace("\r", "")
        msg["Auto-Submitted"] = "auto-replied"
        msg["X-Steward-Run"] = run_id
        msg.set_content(body)
        raw = msg.as_string()
        msg_id = uuid.uuid4().hex[:16]
        pathname = f"outbox/{run_id}-{msg_id}.eml"
        if self._external_mail():
            # Send only after the policy engine/human approval authorized this call.
            # A provider failure raises, so the run fails safe and no outbox row
            # pretends the reply was delivered.
            sent = self.integrations.mail_sender.send(OutboundMail(
                to=to, subject="Re: " + clean(subject, 120), body=body,
                in_reply_to=in_reply_to))
            pathname = sent.path or pathname
        blob_url = self.blob.put(pathname, raw.encode("utf-8"), "message/rfc822") if self.blob else None
        with self.db.write_lock, self.db.session() as s:
            s.add(OutboxMessage(
                id=msg_id, run_id=run_id, kind="reply", to_addr=to,
                subject="Re: " + clean(subject, 120), body=body, in_reply_to=in_reply_to,
                raw_eml=raw, blob_url=blob_url, created_at=utcnow(),
            ))
        return {"id": msg_id, "to": to, "path": pathname}

    def followup_file(self, run_id: str, title: str, body: str) -> dict:
        note_id = uuid.uuid4().hex[:16]
        with self.db.write_lock, self.db.session() as s:
            s.add(Note(id=note_id, run_id=run_id, kind="followup",
                       title=clean(title, 120), body=body, day="", created_at=utcnow()))
        return {"id": note_id, "path": f"followups/{run_id}-{note_id}.md"}

    def hold_for_review(self, run_id: str, source: str, reason: str, flags: list) -> dict:
        src = Path(source)
        raw = src.read_bytes()
        message_id = ""
        try:
            parsed = BytesParser(policy=policy.default).parsebytes(raw)
            message_id = str(parsed["Message-ID"] or "").strip()
        except Exception:  # noqa: BLE001
            message_id = ""
        review_id = uuid.uuid4().hex[:16]
        pathname = f"review/{run_id}-{src.name}"
        blob_url = self.blob.put(pathname, raw, "message/rfc822") if self.blob else None
        with self.db.write_lock, self.db.session() as s:
            existing = s.scalars(select(ReviewItem).where(ReviewItem.run_id == run_id)).first()
            if existing is None:
                s.add(ReviewItem(
                    id=review_id, run_id=run_id, message_id=message_id, file=src.name,
                    reason=reason, flags=flags or [], raw_email_b64=_b64(raw),
                    status="pending", created_at=utcnow(), blob_url=blob_url,
                ))
                review_id = review_id
            else:
                existing.reason = reason
                existing.flags = flags or []
                review_id = existing.id
        return {"id": review_id, "path": f"review/{run_id}-{src.name}"}

    def digest_write(self, run_id: str, day: str, body: str) -> dict:
        note_id = uuid.uuid4().hex[:16]
        with self.db.write_lock, self.db.session() as s:
            s.add(Note(id=note_id, run_id=run_id, kind="digest",
                       title=f"Steward digest {day}", body=body, day=clean(day, 20),
                       created_at=utcnow()))
        return {"id": note_id, "path": f"digests/{clean(day, 20)}.md"}


__all__ = ["DatabaseToolbox", "InboundMessage"]
