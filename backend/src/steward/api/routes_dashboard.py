"""Dashboard overview, agent status/controls and kill-switch endpoints."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from .. import agent_service
from ..agent_service import AgentConflict
from ..db.models import (AgentRun, AuditEvent, CalendarEvent, Contact, InboundMessage,
                         OutboxMessage, ReviewItem)
from ..runtime import Runtime
from ..settings_service import get_settings
from .core import ApiError, Principal, get_rt, require_operator, require_principal
from .schemas import AgentKillIn, KillSwitchIn
from .serializers import calendar_out

router = APIRouter(tags=["agent"])
require_viewer = require_principal


def _count(s, model, *conds) -> int:
    stmt = select(func.count()).select_from(model)
    if conds:
        stmt = stmt.where(*conds)
    return int(s.scalar(stmt) or 0)


def _summarize_event(row: AuditEvent) -> str:
    # Legacy/imported audit rows may not carry a JSON object; never let the
    # overview fail because one event has an unexpected shape.
    d = row.data if isinstance(row.data, dict) else {}
    t = row.type or ""
    if t == "run_start":
        return f"Started run on {d.get('file', 'message')}"
    if t == "run_end":
        reason = str(d.get("reason") or "")[:140]
        return f"Run {d.get('outcome', 'finished')}: {reason}" if reason else f"Run {d.get('outcome', 'finished')}"
    if t == "control":
        action = str(d.get("action") or "control").replace("_", " ")
        actor = str(d.get("by") or "")
        return f"{action} by {actor}" if actor else action
    if t == "auth":
        return f"{d.get('action', 'auth')} {d.get('email', '')}".strip()
    if t == "hold":
        return f"Held for review: {str(d.get('reason') or '')[:140]}"
    if t == "sender_check":
        flags = d.get("flags") or []
        if not flags:
            return "Sender check passed"
        kinds = ", ".join(str(f.get("kind")) for f in flags if isinstance(f, dict))
        return f"Sender flags: {kinds}" if kinds else "Sender check flags"
    if t == "proposal":
        p = d.get("proposal") or {}
        return f"Proposal: {p.get('intent', 'unknown')}"
    if t == "human_approval":
        return f"Human approval by {d.get('by', 'operator')}"
    if t == "kill":
        return f"Kill switch: {str(d.get('reason') or '')[:140]}"
    if t == "step":
        return f"Step: {d.get('name', '')}"
    if t == "llm_call":
        return "LLM call ok" if d.get("ok") else f"LLM call failed: {str(d.get('error') or '')[:100]}"
    if t == "validation":
        return "Validated proposed slots"
    if t == "sanitized":
        return "Email sanitized"
    if t == "error":
        return f"Error: {str(d.get('msg') or '')[:120]}"
    return str(t).replace("_", " ")


@router.get("/dashboard/overview")
def overview(who: Principal = Depends(require_viewer), rt: Runtime = Depends(get_rt)) -> dict:
    now = rt.now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    with rt.db.session() as s:
        outcomes = {str(k): int(v) for k, v in s.execute(
            select(AgentRun.outcome, func.count()).group_by(AgentRun.outcome)
        ).all()}
        run_statuses = {str(k): int(v) for k, v in s.execute(
            select(AgentRun.status, func.count()).group_by(AgentRun.status)
        ).all()}
        inbound_by_status = {str(k): int(v) for k, v in s.execute(
            select(InboundMessage.status, func.count()).group_by(InboundMessage.status)
        ).all()}
        review_by_status = {str(k): int(v) for k, v in s.execute(
            select(ReviewItem.status, func.count()).group_by(ReviewItem.status)
        ).all()}

        recent_runs = [
            agent_service.serialize_run(run, inbound)
            for run, inbound in s.execute(
                select(AgentRun, InboundMessage)
                .outerjoin(InboundMessage, AgentRun.message_id == InboundMessage.message_id)
                .order_by(AgentRun.started_at.desc()).limit(6)
            ).all()
        ]
        pending_reviews = [
            agent_service.serialize_review(r)
            for r in s.scalars(
                select(ReviewItem).where(ReviewItem.status == "pending")
                .order_by(ReviewItem.created_at.desc()).limit(5)
            ).all()
        ]
        upcoming_events = [
            calendar_out(e)
            for e in s.scalars(
                select(CalendarEvent).where(CalendarEvent.end_at >= now)
                .order_by(CalendarEvent.start_at).limit(6)
            ).all()
        ]
        activity_rows = s.scalars(
            select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(12)
        ).all()
        activity = [
            {"seq": r.seq, "ts": r.ts, "run_id": r.run_id, "type": r.type,
             "summary": _summarize_event(r)}
            for r in activity_rows
        ]
        stats = {
            "runs_total": _count(s, AgentRun),
            "runs_today": _count(s, AgentRun, AgentRun.started_at >= today_start),
            "runs_24h": _count(s, AgentRun, AgentRun.started_at >= now - timedelta(hours=24)),
            "outcomes": outcomes,
            "run_statuses": run_statuses,
            "inbound_total": _count(s, InboundMessage),
            "inbound_by_status": inbound_by_status,
            "reviews_total": _count(s, ReviewItem),
            "reviews_by_status": review_by_status,
            "pending_reviews": int(review_by_status.get("pending", 0)),
            "calendar_total": _count(s, CalendarEvent),
            "calendar_upcoming": _count(s, CalendarEvent, CalendarEvent.end_at >= now),
            "calendar_today": _count(s, CalendarEvent, CalendarEvent.end_at >= today_start,
                                     CalendarEvent.start_at < today_start + timedelta(days=1)),
            "outbox_total": _count(s, OutboxMessage),
            "audit_events": _count(s, AuditEvent),
            "contacts_total": _count(s, Contact),
        }

    try:
        ok, bad_seq, n = rt.audit.verify()
    except Exception:  # noqa: BLE001 - overview must load even if the log store fails
        ok, bad_seq, n = False, None, stats["audit_events"]
    queue_stats = rt.queue.stats()
    settings = get_settings(rt.db, rt.cfg)
    return {
        "agent": agent_service.agent_status(rt),
        "kill_switch": rt.kill.state(),
        "stats": stats,
        "queue": queue_stats,
        "audit": {"ok": bool(ok), "first_bad_seq": bad_seq, "events": n},
        "recent_runs": recent_runs,
        "pending_reviews": pending_reviews,
        "upcoming_events": upcoming_events,
        "activity": activity,
        "database": "sqlite" if rt.db.is_sqlite else "postgresql",
        "environment": rt.cfg.steward_env,
        "workspace": {"owner_name": settings.get("owner_name", ""),
                      "owner_address": settings.get("owner_address", ""),
                      "default_timezone": settings.get("default_timezone", "UTC")},
        "features": {"queue_mode": rt.cfg.queue_mode,
                     "inline_jobs": bool(rt.inline_processing),
                     "workflows_enabled": bool(rt.cfg.workflows_enabled),
                     "blob_enabled": bool(rt.cfg.blob_enabled)},
    }


@router.get("/agent/status")
def status(who: Principal = Depends(require_viewer), rt: Runtime = Depends(get_rt)) -> dict:
    return agent_service.agent_status(rt)


@router.post("/agent/start")
def start(who: Principal = Depends(require_operator), rt: Runtime = Depends(get_rt)) -> dict:
    try:
        return agent_service.agent_start(rt, who.actor)
    except AgentConflict as e:
        raise ApiError(409, "agent_conflict", str(e)) from None


@router.post("/agent/stop")
def stop(who: Principal = Depends(require_operator), rt: Runtime = Depends(get_rt)) -> dict:
    try:
        return agent_service.agent_stop(rt, who.actor)
    except AgentConflict as e:
        raise ApiError(409, "agent_conflict", str(e)) from None


@router.post("/agent/resume")
def resume(who: Principal = Depends(require_operator), rt: Runtime = Depends(get_rt)) -> dict:
    try:
        return agent_service.agent_resume(rt, who.actor)
    except AgentConflict as e:
        raise ApiError(409, "agent_conflict", str(e)) from None


@router.post("/agent/kill")
def kill(payload: AgentKillIn | None = None,
         who: Principal = Depends(require_operator), rt: Runtime = Depends(get_rt)) -> dict:
    reason = payload.reason if payload is not None else None
    return agent_service.agent_kill(rt, who.actor, reason or "dashboard kill switch")


@router.get("/agent/kill-switch")
def kill_switch_state(who: Principal = Depends(require_viewer),
                      rt: Runtime = Depends(get_rt)) -> dict:
    return rt.kill.state()


@router.post("/agent/kill-switch")
def kill_switch_set(payload: KillSwitchIn, who: Principal = Depends(require_operator),
                    rt: Runtime = Depends(get_rt)) -> dict:
    if payload.active:
        return agent_service.agent_kill(rt, who.actor, payload.reason or "dashboard kill switch")
    if rt.kill.state()["active"]:
        state = agent_service.agent_resume(rt, who.actor)
    else:
        state = agent_service.agent_status(rt)
    return state
