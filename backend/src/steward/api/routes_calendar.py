"""Calendar endpoints: expanded range listing plus create/edit/delete."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from ..db.models import CalendarEvent, ensure_utc
from ..ics import occurrences
from ..runtime import Runtime
from .core import ApiError, Principal, audit_control, get_rt, require_operator, require_principal, to_utc
from .schemas import CalendarCreateIn, CalendarUpdateIn
from .serializers import calendar_out

router = APIRouter(prefix="/calendar", tags=["calendar"])
require_viewer = require_principal

MAX_RANGE = timedelta(days=800)
MAX_ITEMS = 3000


def _parse_dt(value: str, field: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        raise ApiError(422, "invalid_datetime",
                       f"{field} must be an ISO-8601 datetime.") from None
    return to_utc(dt, field=field)


def _stored_dt(value) -> datetime:
    dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _clean_rrule(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip().upper()
    if not text:
        return None
    if len(text) > 300 or "\n" in text or "\r" in text:
        raise ApiError(422, "invalid_rrule", "rrule must be a single line of at most 300 characters.")
    return text


def _validate_rrule(rrule: str | None, start: datetime, end: datetime) -> None:
    if not rrule:
        return
    try:
        occurrences({"start": start, "end": end, "rrule": rrule, "exdates": [], "rdates": []},
                    start, start + timedelta(days=370))
    except (ValueError, TypeError, KeyError) as e:
        raise ApiError(422, "invalid_rrule", f"Unsupported or invalid RRULE: {e}") from None


def _validate_bounds(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    start = to_utc(start, field="start")
    end = to_utc(end, field="end")
    if end <= start:
        raise ApiError(422, "invalid_time_range", "end must be after start.")
    if end - start > timedelta(days=366):
        raise ApiError(422, "invalid_time_range", "Calendar events may span at most 366 days.")
    return start, end


@router.get("")
def list_calendar(start: str | None = Query(default=None, max_length=64),
                  end: str | None = Query(default=None, max_length=64),
                  who: Principal = Depends(require_viewer),
                  rt: Runtime = Depends(get_rt)) -> dict:
    now = rt.now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    lo = _parse_dt(start, "start") if start else now.astimezone(timezone.utc) - timedelta(days=7)
    hi = _parse_dt(end, "end") if end else lo + timedelta(days=37)
    if hi <= lo:
        raise ApiError(422, "invalid_time_range", "end must be after start.")
    if hi - lo > MAX_RANGE:
        raise ApiError(422, "range_too_large", "Requested calendar range is too large.")

    with rt.db.session() as s:
        rows = s.scalars(select(CalendarEvent).order_by(CalendarEvent.start_at)).all()

    items: list[dict] = []
    for row in rows:
        ev_start = ensure_utc(row.start_at)
        ev_end = ensure_utc(row.end_at)
        if ev_start is None or ev_end is None:
            continue
        try:
            exdates = [_stored_dt(x) for x in (row.exdates or [])]
            rdates = [_stored_dt(x) for x in (row.rdates or [])]
            blocks = occurrences(
                {"start": ev_start, "end": ev_end, "rrule": row.rrule,
                 "exdates": exdates, "rdates": rdates},
                lo, hi,
            )
        except (ValueError, TypeError) as e:
            if ev_end > lo and ev_start < hi:
                item = calendar_out(row)
                item["unreadable"] = True
                item["reason"] = str(e)[:160]
                items.append(item)
            continue
        recurring = bool(row.rrule or row.rdates)
        for b_start, b_end in blocks:
            items.append(calendar_out(row, start=b_start, end=b_end, occurrence=recurring))
            if len(items) > MAX_ITEMS:
                raise ApiError(422, "range_too_large",
                               "Too many calendar occurrences in the requested range.")
    items.sort(key=lambda x: x.get("start") or "")
    return {"items": items, "start": lo.isoformat(), "end": hi.isoformat(),
            "count": len(items)}


@router.post("", status_code=201)
def create_event(payload: CalendarCreateIn, who: Principal = Depends(require_operator),
                 rt: Runtime = Depends(get_rt)) -> dict:
    summary = (payload.summary or "").strip()
    if not summary:
        raise ApiError(422, "invalid_summary", "summary must not be empty.")
    start, end = _validate_bounds(payload.start, payload.end)
    rrule = _clean_rrule(payload.rrule)
    _validate_rrule(rrule, start, end)
    now = rt.now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    event_id = uuid.uuid4().hex[:16]
    uid = f"steward-ui-{uuid.uuid4().hex[:12]}@agentware.test"
    row = CalendarEvent(
        id=event_id, uid=uid, summary=summary[:300], status=payload.status,
        start_at=start, end_at=end, rrule=rrule, exdates=[], rdates=[],
        source="dashboard", run_id=None, created_at=now.astimezone(timezone.utc),
    )
    with rt.db.write_lock, rt.db.session() as s:
        s.add(row)
    audit_control(rt, "calendar_create", who.actor, event_id=event_id, summary=row.summary,
                  start=start.isoformat(), end=end.isoformat(), rrule=rrule)
    return calendar_out(row)


@router.patch("/{event_id}")
def update_event(event_id: str, payload: CalendarUpdateIn,
                 who: Principal = Depends(require_operator),
                 rt: Runtime = Depends(get_rt)) -> dict:
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        raise ApiError(422, "empty_update", "No fields were provided to update.")
    with rt.db.write_lock, rt.db.session() as s:
        row = s.get(CalendarEvent, event_id)
        if row is None:
            raise ApiError(404, "event_not_found", "Calendar event not found.")
        if "summary" in fields:
            if fields["summary"] is None or not fields["summary"].strip():
                raise ApiError(422, "invalid_summary", "summary must not be empty.")
            row.summary = fields["summary"].strip()[:300]
        start = to_utc(fields["start"], field="start") if fields.get("start") is not None else ensure_utc(row.start_at)
        end = to_utc(fields["end"], field="end") if fields.get("end") is not None else ensure_utc(row.end_at)
        if fields.get("start") is None and "start" in fields:
            raise ApiError(422, "invalid_datetime", "start cannot be null.")
        if fields.get("end") is None and "end" in fields:
            raise ApiError(422, "invalid_datetime", "end cannot be null.")
        start, end = _validate_bounds(start, end)
        if "status" in fields:
            if fields["status"] is None:
                raise ApiError(422, "invalid_status", "status cannot be null.")
            row.status = fields["status"]
        if "rrule" in fields:
            new_rrule = _clean_rrule(fields["rrule"])
            _validate_rrule(new_rrule, start, end)
            row.rrule = new_rrule
        else:
            _validate_rrule(row.rrule, start, end)
        row.start_at, row.end_at = start, end
        s.flush()
        out = calendar_out(row)
    changed = sorted(fields.keys())
    audit_control(rt, "calendar_update", who.actor, event_id=event_id, fields=changed)
    return out


@router.delete("/{event_id}")
def delete_event(event_id: str, who: Principal = Depends(require_operator),
                 rt: Runtime = Depends(get_rt)) -> dict:
    with rt.db.write_lock, rt.db.session() as s:
        row = s.get(CalendarEvent, event_id)
        if row is None:
            raise ApiError(404, "event_not_found", "Calendar event not found.")
        summary, uid = row.summary, row.uid
        s.delete(row)
    audit_control(rt, "calendar_delete", who.actor, event_id=event_id, uid=uid, summary=summary)
    return {"deleted": True, "id": event_id}
