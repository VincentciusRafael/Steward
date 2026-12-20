"""Deterministic validation. Plain code, no LLM, decides what is real."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from .ics import parse_ics_dt, parse_vevents, zone
from .models import Slot

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DAY_HOURS = {"morning": 10, "afternoon": 14, "evening": 17}
INTENTS = {"meeting_request", "calendar_invite", "newsletter", "other"}
KEYS = {"intent", "duration_minutes", "timezone", "candidates", "summary", "needs_human"}
CAND_KEYS = {"weekday", "date", "part_of_day", "time", "week"}

TZ_HINTS = [
    (re.compile(r"\b(uk time|london|bst|gmt)\b", re.I), "Europe/London"),
    (re.compile(r"\b(pacific|pst|pdt|los angeles|san francisco)\b", re.I), "America/Los_Angeles"),
    (re.compile(r"\b(eastern|est|edt|new york)\b", re.I), "America/New_York"),
    (re.compile(r"\b(cet|cest|paris|berlin)\b", re.I), "Europe/Paris"),
    (re.compile(r"\b(wib|jakarta)\b", re.I), "Asia/Jakarta"),
    (re.compile(r"\butc\b", re.I), "UTC"),
]


def detect_tz_hints(text: str) -> list[str]:
    out: list[str] = []
    for rx, name in TZ_HINTS:
        if rx.search(text) and name not in out:
            out.append(name)
    return out


def validate_proposal(obj: object) -> list[str]:
    """Schema check for what the LLM returned. Empty list means valid."""
    if not isinstance(obj, dict):
        return ["proposal is not a JSON object"]
    errs = [f"unexpected key {k!r}" for k in obj if k not in KEYS]
    if obj.get("intent") not in INTENTS:
        errs.append("intent missing or not allowed")
    d = obj.get("duration_minutes")
    if d is not None and not (isinstance(d, int) and not isinstance(d, bool) and 5 <= d <= 480):
        errs.append("duration_minutes must be an integer from 5 to 480")
    tz = obj.get("timezone")
    if tz is not None:
        try:
            zone(tz)
        except (ValueError, TypeError):
            errs.append("timezone is not a known IANA zone")
    cands = obj.get("candidates", [])
    if not isinstance(cands, list) or len(cands) > 8:
        errs.append("candidates must be a list of at most 8")
        cands = []
    for c in cands:
        if not isinstance(c, dict) or set(c) - CAND_KEYS:
            errs.append("candidate has unexpected shape")
            continue
        if c.get("weekday") and str(c["weekday"]).lower() not in WEEKDAYS:
            errs.append("candidate weekday invalid")
        if c.get("part_of_day") and c["part_of_day"] not in DAY_HOURS:
            errs.append("candidate part_of_day invalid")
        if c.get("week") and c["week"] not in ("this", "next"):
            errs.append("candidate week invalid")
        if c.get("time") and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(c["time"])):
            errs.append("candidate time must be HH:MM (24h)")
    if "summary" in obj and (not isinstance(obj["summary"], str) or len(obj["summary"]) > 300):
        errs.append("summary must be a string of at most 300 characters")
    if "needs_human" in obj and not isinstance(obj["needs_human"], bool):
        errs.append("needs_human must be a boolean")
    return errs


def resolve_candidates(p: dict, ref: datetime, default_tz: str,
                       now: datetime | None = None) -> tuple[list[Slot], list[str]]:
    """Turn symbolic candidates into real, future, timezone-aware slots.

    `ref` (the mail date) anchors relative words like "next week". "Future" is judged against
    max(ref, now), so an old email processed late cannot book a day that has already passed."""
    floor = max(ref, now) if now is not None else ref
    tzname = p.get("timezone") or default_tz
    z = zone(tzname)
    dur = p.get("duration_minutes") or 30
    ref_local = ref.astimezone(z)
    slots: list[Slot] = []
    errors: list[str] = []
    for c in p.get("candidates", []):
        try:
            if c.get("date"):
                d = date.fromisoformat(c["date"])
            elif c.get("weekday"):
                wd = WEEKDAYS.index(str(c["weekday"]).lower())
                week = c.get("week")
                if week == "next":
                    monday = ref_local.date() - timedelta(days=ref_local.weekday()) + timedelta(days=7)
                    d = monday + timedelta(days=wd)
                else:
                    delta = (wd - ref_local.weekday()) % 7
                    if week != "this" and delta == 0:
                        delta = 7        # an unqualified weekday means the next one, not today
                    d = ref_local.date() + timedelta(days=delta)
            else:
                errors.append("candidate has neither a date nor a weekday")
                continue
            if c.get("time"):
                hh, mm = (int(x) for x in str(c["time"]).split(":", 1))
            else:
                hh, mm = DAY_HOURS.get(c.get("part_of_day") or "morning", 10), 0
            start = datetime(d.year, d.month, d.day, hh, mm, tzinfo=z)
        except (ValueError, TypeError) as e:
            errors.append(f"candidate not a real date/time: {e}")
            continue
        if start <= floor:
            errors.append(f"candidate {start.isoformat()} is in the past")
            continue
        end = start + timedelta(minutes=dur)
        if not any(s.start == start for s in slots):
            slots.append(Slot(start, end, tzname))
    return slots, errors


def check_invite(ics_text: str, body_text: str) -> tuple[Slot | None, str, list[str]]:
    """Validate a calendar attachment. Returns (slot, summary, conflicts)."""
    events = parse_vevents(ics_text)
    if not events:
        return None, "", ["calendar attachment contains no event"]
    ev = events[0]
    conflicts: list[str] = []
    tz_s = ev.get("DTSTART_PARAMS", {}).get("TZID")
    tz_e = ev.get("DTEND_PARAMS", {}).get("TZID", tz_s)
    raw_s, raw_e = ev.get("DTSTART"), ev.get("DTEND")
    start = end = None
    if not raw_s or not raw_e:
        conflicts.append("event is missing a start or an end")
    else:
        # Compare raw text first: it still works when the date itself is impossible.
        if tz_s == tz_e and raw_e.rstrip("Z") <= raw_s.rstrip("Z") and len(raw_e) == len(raw_s):
            conflicts.append(f"event ends before it starts ({raw_s} to {raw_e})")
        try:
            start = parse_ics_dt(raw_s, tz_s)
        except ValueError as e:
            conflicts.append(f"start is not a real date/time: {e} ({raw_s})")
        try:
            end = parse_ics_dt(raw_e, tz_e)
        except ValueError as e:
            if str(e) not in " ".join(conflicts):
                conflicts.append(f"end is not a real date/time: {e} ({raw_e})")
        if start and end and end <= start and not any("ends before" in c for c in conflicts):
            conflicts.append("event ends before it starts")
    if ev.get("_INCOMPLETE"):
        conflicts.append("event is not closed with END:VEVENT")
    hints = detect_tz_hints(body_text)
    if tz_s and hints and tz_s not in hints:
        conflicts.append(f"invite time zone {tz_s} disagrees with the email text ({', '.join(hints)})")
    if conflicts or not (start and end):
        return None, ev.get("SUMMARY", ""), conflicts
    return Slot(start, end, tz_s or "UTC"), ev.get("SUMMARY", ""), []
