"""Serializers shared by several API routes."""
from __future__ import annotations

from datetime import datetime

from ..db.models import CalendarEvent, Note, OutboxMessage, ensure_utc


def _iso(dt: datetime | None) -> str | None:
    dt = ensure_utc(dt)
    return dt.isoformat() if dt else None


def calendar_out(row: CalendarEvent, *, start: datetime | None = None,
                 end: datetime | None = None, occurrence: bool = False) -> dict:
    return {
        "id": row.id,
        "uid": row.uid,
        "summary": row.summary,
        "status": row.status,
        "start": _iso(start or row.start_at),
        "end": _iso(end or row.end_at),
        "rrule": row.rrule,
        "exdates": row.exdates or [],
        "rdates": row.rdates or [],
        "source": row.source,
        "run_id": row.run_id,
        "recurring": bool(row.rrule or row.rdates),
        "occurrence": bool(occurrence),
        "created_at": _iso(row.created_at),
    }


def outbox_out(row: OutboxMessage, *, full: bool = False) -> dict:
    item = {
        "id": row.id,
        "run_id": row.run_id,
        "kind": row.kind,
        "to_addr": row.to_addr,
        "subject": row.subject,
        "preview": (row.body or "")[:500],
        "body_length": len(row.body or ""),
        "in_reply_to": row.in_reply_to,
        "blob_url": row.blob_url,
        "created_at": _iso(row.created_at),
    }
    if full:
        item["body"] = row.body or ""
        item["raw_eml"] = row.raw_eml or ""
    return item


def note_out(row: Note) -> dict:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "kind": row.kind,
        "title": row.title,
        "body": row.body or "",
        "day": row.day or "",
        "created_at": _iso(row.created_at),
    }
