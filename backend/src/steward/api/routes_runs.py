"""Runs history, run detail, audit log and outbox endpoints."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Text, cast, func, or_, select

from .. import agent_service
from ..db.models import (AgentRun, AuditEvent, InboundMessage, Note, OutboxMessage,
                         ReviewItem)
from ..runtime import Runtime
from .core import ApiError, Principal, get_rt, require_principal
from .serializers import note_out, outbox_out

router = APIRouter(tags=["runs"])


@router.get("/runs")
def list_runs(outcome: str | None = Query(default=None, max_length=40),
              status: str | None = Query(default=None, max_length=30),
              q: str = Query(default="", max_length=200),
              limit: int = Query(default=50, ge=1, le=200),
              offset: int = Query(default=0, ge=0),
              who: Principal = Depends(require_principal),
              rt: Runtime = Depends(get_rt)) -> dict:
    return agent_service.list_runs(rt, outcome=outcome or None, status=status or None,
                                   q=q, limit=limit, offset=offset)


@router.get("/runs/{run_id}")
def get_run(run_id: str, who: Principal = Depends(require_principal),
            rt: Runtime = Depends(get_rt)) -> dict:
    with rt.db.session() as s:
        row = s.get(AgentRun, run_id)
        if row is None:
            raise ApiError(404, "run_not_found", "Run not found.")
        inbound = None
        if row.message_id:
            inbound = s.scalars(
                select(InboundMessage).where(InboundMessage.message_id == row.message_id)
            ).first()
        review = s.scalars(
            select(ReviewItem).where(ReviewItem.run_id == run_id)
            .order_by(ReviewItem.created_at.desc())
        ).first()
        outbox = s.scalars(
            select(OutboxMessage).where(OutboxMessage.run_id == run_id)
            .order_by(OutboxMessage.created_at)
        ).all()
        notes = s.scalars(
            select(Note).where(Note.run_id == run_id).order_by(Note.created_at)
        ).all()
        run = agent_service.serialize_run(row, inbound)
        run["trace"] = row.trace or {}
        detail = {
            "run": run,
            "events": rt.audit.events(run_id),
            "inbound": agent_service.serialize_inbound(inbound, full=True) if inbound else None,
            "review": agent_service.serialize_review(review, full=True) if review else None,
            "outbox": [outbox_out(o, full=True) for o in outbox],
            "notes": [note_out(n) for n in notes],
        }
    return detail


def _event_dict(row: AuditEvent) -> dict:
    return {"seq": row.seq, "ts": row.ts, "run_id": row.run_id, "type": row.type,
            "data": row.data or {}, "prev": row.prev, "hash": row.hash}


@router.get("/audit")
def list_audit(type: str | None = Query(default=None, max_length=40),
               run_id: str | None = Query(default=None, max_length=80),
               q: str = Query(default="", max_length=200),
               limit: int = Query(default=50, ge=1, le=200),
               offset: int = Query(default=0, ge=0),
               who: Principal = Depends(require_principal),
               rt: Runtime = Depends(get_rt)) -> dict:
    conds = []
    if type:
        conds.append(AuditEvent.type == type)
    if run_id:
        conds.append(AuditEvent.run_id == run_id)
    if q.strip():
        needle = f"%{q.strip()}%"
        conds.append(or_(
            AuditEvent.run_id.ilike(needle), AuditEvent.type.ilike(needle),
            cast(AuditEvent.data, Text).ilike(needle),
        ))
    with rt.db.session() as s:
        count_stmt = select(func.count()).select_from(AuditEvent)
        stmt = select(AuditEvent)
        if conds:
            count_stmt = count_stmt.where(*conds)
            stmt = stmt.where(*conds)
        total = int(s.scalar(count_stmt) or 0)
        rows = s.scalars(
            stmt.order_by(AuditEvent.seq.desc()).offset(offset).limit(limit)
        ).all()
        items = [_event_dict(r) for r in rows]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/audit/verify")
def verify_audit(who: Principal = Depends(require_principal),
                 rt: Runtime = Depends(get_rt)) -> dict:
    ok, first_bad_seq, count = rt.audit.verify()
    return {"ok": bool(ok), "first_bad_seq": first_bad_seq, "events": count,
            "verified_at": datetime.now(timezone.utc).isoformat()}


@router.get("/outbox")
def list_outbox(run_id: str | None = Query(default=None, max_length=80),
                limit: int = Query(default=50, ge=1, le=200),
                offset: int = Query(default=0, ge=0),
                who: Principal = Depends(require_principal),
                rt: Runtime = Depends(get_rt)) -> dict:
    with rt.db.session() as s:
        conds = [OutboxMessage.run_id == run_id] if run_id else []
        count_stmt = select(func.count()).select_from(OutboxMessage)
        stmt = select(OutboxMessage)
        if conds:
            count_stmt = count_stmt.where(*conds)
            stmt = stmt.where(*conds)
        total = int(s.scalar(count_stmt) or 0)
        rows = s.scalars(
            stmt.order_by(OutboxMessage.created_at.desc()).offset(offset).limit(limit)
        ).all()
        items = [outbox_out(r) for r in rows]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/outbox/{message_id}")
def get_outbox(message_id: str, who: Principal = Depends(require_principal),
               rt: Runtime = Depends(get_rt)) -> dict:
    with rt.db.session() as s:
        row = s.get(OutboxMessage, message_id)
        if row is None:
            raise ApiError(404, "outbox_not_found", "Outbox message not found.")
        return outbox_out(row, full=True)
