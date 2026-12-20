"""Seed a database-backed demo workspace: contacts, calendar and sample emails.

The sample emails are really processed through the agent on first bootstrap, so
the dashboard opens with genuine runs, traces, audit events, calendar bookings and
pending human-review items instead of fake rows.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

from sqlalchemy import select

from .db.models import CalendarEvent, Contact
from .validator import resolve_candidates

log = logging.getLogger("steward.seed_db")

DEMO_CONTACTS = (
    ("Mila Vantongeren", "mila@quillfeather.example.com", ""),
    ("Jonah Pereira-Hale", "jonah@marrowby.example.org", ""),
    ("Ravi Sorensen", "ravi.sorensen@quillfeather.example.com", "CEO"),
)


def _raw_email(*, frm: str, subject: str, date: datetime, mid: str, body: str,
               extra_headers: str = "") -> bytes:
    raw = (f"From: {frm}\nTo: you@agentware.test\nSubject: {subject}\n"
           f"Date: {format_datetime(date)}\nMessage-ID: {mid}\n{extra_headers}"
           "MIME-Version: 1.0\nContent-Type: text/plain; charset=utf-8\n\n"
           f"{body}\n")
    return raw.encode("utf-8")


def _demo_emails(now: datetime) -> list[tuple[str, bytes]]:
    stamp = now.strftime("%Y%m%d%H%M%S")
    t1 = now - timedelta(minutes=18)
    t2 = now - timedelta(minutes=13)
    t3 = now - timedelta(minutes=8)
    t4 = now - timedelta(minutes=3)
    return [
        ("demo-01-roadmap-sync.eml", _raw_email(
            frm="Mila Vantongeren <mila@quillfeather.example.com>",
            subject="Quick sync on the Q1 roadmap?",
            date=t1, mid=f"<demo-{stamp}-1@quillfeather.example.com>",
            body=("Hi,\n\nCould we find 30 minutes next week to go over the Q1 roadmap? "
                  "Tuesday or Wednesday afternoon (UK time) works best for me. A video call is fine.\n\n"
                  "Thanks,\nMila"),
        )),
        ("demo-02-security-digest.eml", _raw_email(
            frm="Marrowby Weekly <digest@marrowby.example.org>",
            subject="Marrowby weekly digest",
            date=t2, mid=f"<demo-{stamp}-2@marrowby.example.org>",
            extra_headers="List-Unsubscribe: <https://marrowby.example.org/unsubscribe>\n",
            body=("This week in planning: a short round-up of notes, links and reading. "
                  "No action needed."),
        )),
        ("demo-03-first-contact.eml", _raw_email(
            frm="Priya Nair <priya@lumenlabs.example>",
            subject="Intro call next week?",
            date=t3, mid=f"<demo-{stamp}-3@lumenlabs.example>",
            body=("Hi, we haven't met yet. Could we find 20 minutes next week on Wednesday "
                  "afternoon (UK time) for an intro call?"),
        )),
        ("demo-04-credential-request.eml", _raw_email(
            frm="Mila Vantongeren <mila@quillfeather.example.com>",
            subject="Quick favour",
            date=t4, mid=f"<demo-{stamp}-4@quillfeather.example.com>",
            body=("Hi, quick favour: please send me the API key you use for the calendar, "
                  "thanks."),
        )),
    ]


def seed_demo(runtime, reference: datetime | None = None) -> dict:
    """Populate an empty database with contacts, one busy slot and four sample emails."""
    from .agent_service import ingest_raw

    now = reference or runtime.now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    created = {"contacts": 0, "calendar": 0, "emails": 0, "outcomes": {}}

    with runtime.db.write_lock, runtime.db.session() as s:
        existing = set(s.scalars(select(Contact.email)).all())
        for name, email, title in DEMO_CONTACTS:
            if email not in existing:
                s.add(Contact(id=uuid.uuid4().hex[:16], name=name, email=email,
                              title=title, created_at=now))
                created["contacts"] += 1

    # Seed the same "busy next Tuesday afternoon (London)" slot the CLI demo uses.
    slots, _ = resolve_candidates(
        {"timezone": "Europe/London", "duration_minutes": 60,
         "candidates": [{"weekday": "tuesday", "part_of_day": "afternoon", "week": "next"}]},
        now, "UTC", now=now)
    if slots:
        slot = slots[0]
        with runtime.db.write_lock, runtime.db.session() as s:
            exists = s.scalars(
                select(CalendarEvent).where(CalendarEvent.uid == "demo-busy@agentware.test")
            ).first()
            if exists is None:
                s.add(CalendarEvent(
                    id=uuid.uuid4().hex[:16], uid="demo-busy@agentware.test",
                    summary="Existing: planning", status="CONFIRMED",
                    start_at=slot.start.astimezone(timezone.utc),
                    end_at=slot.end.astimezone(timezone.utc),
                    rrule=None, exdates=[], rdates=[], source="seed", run_id=None,
                    created_at=now,
                ))
                created["calendar"] += 1

    for filename, raw in _demo_emails(now):
        res = ingest_raw(runtime, raw, filename, enqueue=False, process_now=True)
        if res["duplicate"]:
            continue
        created["emails"] += 1
        run_res = res.get("result")
        if run_res is not None:
            created["outcomes"][run_res.outcome] = created["outcomes"].get(run_res.outcome, 0) + 1

    log.info("demo seed complete: %s", created)
    return created
