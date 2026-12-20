"""Agent operations over the database: ingest, process, review, and agent controls."""
from __future__ import annotations

import base64
import logging
import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from .db.engine import Database
from .db.models import (AgentRun, InboundMessage, ReviewAction, ReviewItem, ensure_utc)
from .mailparse import parse_mail
from .models import Outcome
from .settings_service import get_agent_state, set_agent_state

log = logging.getLogger("steward.agent")

MAX_EMAIL_BYTES = 2_000_000
SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")
OUTCOME_TO_STATUS = {
    Outcome.BOOKED: "processed",
    Outcome.REPLIED_NO_SLOT: "processed",
    Outcome.FILED: "processed",
    Outcome.HELD: "held",
    Outcome.HALTED: "halted",
    Outcome.FAILED: "failed",
    Outcome.DUPLICATE: "duplicate",
}


class AgentConflict(Exception):
    """The requested control/action conflicts with the current agent state."""


class ReviewNotFound(LookupError):
    pass


class ReviewConflict(Exception):
    pass


class ReviewInvalid(ValueError):
    """The requested review change is malformed (maps to HTTP 422)."""


def _iso(dt: datetime | None) -> str | None:
    dt = ensure_utc(dt)
    return dt.isoformat() if dt else None


def safe_filename(name: str | None) -> str:
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = SAFE_FILENAME.sub("_", base).strip("._")[:120]
    return cleaned or "message.eml"


# ---------------------------------------------------------------------------
# Agent status and controls
# ---------------------------------------------------------------------------
def agent_status(runtime) -> dict:
    ks = runtime.kill.state()
    state = get_agent_state(runtime.db)
    if ks["active"]:
        status = "killed"
    elif state == "paused":
        status = "paused"
    else:
        status = "running"
    eff = runtime.effective_cfg()
    provider = eff.llm_provider
    model = "mock-rules-v1" if provider == "mock" else eff.llm_model
    available = provider == "mock" or bool(eff.anthropic_api_key)
    return {
        "status": status, "state": state,
        "kill_active": bool(ks["active"]), "kill_reason": ks["reason"],
        "kill_updated_at": ks["updated_at"], "kill_updated_by": ks["updated_by"],
        "llm": {"provider": provider, "model": model, "available": available},
        "environment": runtime.cfg.steward_env,
    }


def _control(runtime, action: str, actor: str, **data) -> None:
    runtime.audit.append("control", "control", {"action": action, "by": actor, **data})


def agent_start(runtime, actor: str) -> dict:
    if runtime.kill.state()["active"]:
        raise AgentConflict("Kill switch is active. Resume the agent instead of starting it.")
    set_agent_state(runtime.db, "running", actor)
    _control(runtime, "agent_start", actor)
    return agent_status(runtime)


def agent_stop(runtime, actor: str) -> dict:
    if runtime.kill.state()["active"]:
        raise AgentConflict("Kill switch is active. Use resume to restart the agent.")
    set_agent_state(runtime.db, "paused", actor)
    _control(runtime, "agent_stop", actor)
    return agent_status(runtime)


def agent_resume(runtime, actor: str) -> dict:
    runtime.kill.clear(by=actor)
    set_agent_state(runtime.db, "running", actor)
    _control(runtime, "agent_resume", actor)
    from . import jobs
    try:
        jobs.kick(runtime)
    except Exception:  # noqa: BLE001 - resuming must succeed even if the kick fails
        log.exception("queue kick after resume failed")
    return agent_status(runtime)


def agent_kill(runtime, actor: str, reason: str = "dashboard kill switch") -> dict:
    clean = (reason or "dashboard kill switch").strip()[:200] or "dashboard kill switch"
    runtime.kill.trigger(clean, persist=True, by=actor)
    set_agent_state(runtime.db, "killed", actor)
    _control(runtime, "agent_kill", actor, reason=clean)
    return agent_status(runtime)


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------
def serialize_inbound(row: InboundMessage, *, full: bool = False) -> dict:
    out = {
        "id": row.id, "message_id": row.message_id, "filename": row.filename,
        "from_name": row.from_name, "from_addr": row.from_addr, "subject": row.subject,
        "received_at": _iso(row.received_at),
        "preview": (row.visible_text or "")[:280],
        "hidden_count": len(row.hidden or []),
        "injection_phrases": row.injection_phrases or [],
        "status": row.status, "outcome": row.outcome or "", "reason": row.reason or "",
        "run_id": row.run_id, "flags": row.flags or [], "blob_url": row.blob_url,
        "created_at": _iso(row.created_at), "updated_at": _iso(row.updated_at),
    }
    if full:
        out["visible_text"] = row.visible_text or ""
        out["hidden"] = row.hidden or []
        try:
            out["raw_email"] = base64.b64decode(row.raw_email_b64 or "").decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            out["raw_email"] = ""
    return out


def serialize_run(row: AgentRun, inbound: InboundMessage | None = None) -> dict:
    return {
        "run_id": row.run_id, "file": row.file, "message_id": row.message_id,
        "subject": inbound.subject if inbound is not None else "",
        "from_addr": inbound.from_addr if inbound is not None else "",
        "outcome": row.outcome, "reason": row.reason or "",
        "llm": row.llm or "", "model": row.model or "", "steps": row.steps,
        "input_tokens": row.input_tokens, "output_tokens": row.output_tokens,
        "cost_usd": row.cost_usd, "flags": row.flags or [], "status": row.status,
        "error": row.error, "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
        "trace_sha256": row.trace_sha256,
    }


def _review_email(row: ReviewItem, *, full: bool = False) -> dict | None:
    try:
        raw = base64.b64decode(row.raw_email_b64 or "")
        if not raw:
            return None
        mail = parse_mail(raw)
    except Exception:  # noqa: BLE001
        return None
    text = mail.visible_text or ""
    return {
        "from_name": mail.from_name, "from_addr": mail.from_addr, "subject": mail.subject,
        "date": mail.date.isoformat(), "visible_text": text if full else text[:800],
        "truncated": (not full) and len(text) > 800,
        "hidden": mail.hidden, "injection_phrases": mail.injection_phrases,
    }


def serialize_review(row: ReviewItem, *, full: bool = False) -> dict:
    return {
        "id": row.id, "run_id": row.run_id, "message_id": row.message_id,
        "file": row.file, "reason": row.reason or "", "flags": row.flags or [],
        "status": row.status, "created_at": _iso(row.created_at),
        "reviewed_at": _iso(row.reviewed_at), "reviewed_by": row.reviewed_by,
        "note": row.note or "", "resolution_run_id": row.resolution_run_id,
        "resolution_outcome": row.resolution_outcome or "",
        "blob_url": row.blob_url, "draft": row.draft or None,
        "email": _review_email(row, full=full),
    }


# ---------------------------------------------------------------------------
# Ingestion and processing
# ---------------------------------------------------------------------------
def ingest_raw(runtime, raw: bytes, filename: str = "message.eml", *,
               enqueue: bool = True, process_now: bool = False) -> dict:
    """Store an inbound RFC822 message (deduplicated by Message-ID) and queue it."""
    if not isinstance(raw, (bytes, bytearray)) or not raw.strip():
        raise ValueError("email content is empty")
    raw = bytes(raw)
    if len(raw) > MAX_EMAIL_BYTES:
        raise ValueError(f"email is too large (limit {MAX_EMAIL_BYTES} bytes)")
    parsed = parse_mail(raw)
    name = safe_filename(filename)
    mid = parsed.message_id
    now = runtime.now()

    with runtime.db.session() as s:
        existing = s.scalars(select(InboundMessage).where(InboundMessage.message_id == mid)).first()
        if existing is not None:
            existing_id = existing.id
            return {"id": existing_id, "duplicate": True, "job": None, "result": None}

    inbound_id = uuid.uuid4().hex[:16]
    blob_url = runtime.blob.put(f"inbox/{inbound_id}-{name}", raw, "message/rfc822")
    row = InboundMessage(
        id=inbound_id, message_id=mid, filename=name,
        from_name=parsed.from_name, from_addr=parsed.from_addr, subject=parsed.subject,
        received_at=parsed.date.astimezone(timezone.utc), visible_text=parsed.visible_text,
        hidden=parsed.hidden, injection_phrases=parsed.injection_phrases,
        raw_email_b64=base64.b64encode(raw).decode("ascii"),
        status="queued", outcome="", reason="", flags=[], blob_url=blob_url,
        created_at=now, updated_at=now,
    )
    try:
        with runtime.db.write_lock, runtime.db.session() as s:
            s.add(row)
    except IntegrityError:
        with runtime.db.session() as s:
            existing = s.scalars(select(InboundMessage).where(InboundMessage.message_id == mid)).first()
            if existing is not None:
                return {"id": existing.id, "duplicate": True, "job": None, "result": None}
        raise

    job = None
    result = None
    if process_now:
        result = process_inbound(runtime, inbound_id)
    elif enqueue:
        from . import jobs
        job = jobs.enqueue_process_email(runtime, inbound_id)
    return {"id": inbound_id, "duplicate": False, "job": job, "result": result}


def process_inbound(runtime, inbound_id: str, *, approval: dict | None = None):
    """Run the agent over one stored inbound message and persist the outcome."""
    with runtime.db.session() as s:
        row = s.get(InboundMessage, inbound_id)
        if row is None:
            return None
        raw = base64.b64decode(row.raw_email_b64 or "")
        filename = row.filename or "message.eml"
    with runtime.db.write_lock, runtime.db.session() as s:
        row = s.get(InboundMessage, inbound_id)
        if row is not None:
            row.status = "processing"
            row.updated_at = datetime.now(timezone.utc)
    runner = runtime.make_runner()
    res = runner.process_bytes(raw, filename, approval=approval)
    status = OUTCOME_TO_STATUS.get(res.outcome, res.outcome)
    with runtime.db.write_lock, runtime.db.session() as s:
        row = s.get(InboundMessage, inbound_id)
        if row is not None:
            row.status = status
            row.outcome = res.outcome
            row.reason = res.reason
            row.run_id = res.run_id
            row.flags = [f.to_dict() for f in res.flags]
            row.updated_at = datetime.now(timezone.utc)
    return res


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------
def get_inbound(runtime, inbound_id: str) -> InboundMessage | None:
    with runtime.db.session() as s:
        return s.get(InboundMessage, inbound_id)


def get_run(runtime, run_id: str) -> AgentRun | None:
    with runtime.db.session() as s:
        return s.get(AgentRun, run_id)


def list_inbound(runtime, *, status: str | None = None, outcome: str | None = None,
                 q: str = "", limit: int = 50, offset: int = 0) -> dict:
    limit = max(1, min(200, int(limit)))
    offset = max(0, int(offset))
    conds = []
    if status:
        conds.append(InboundMessage.status == status)
    if outcome:
        conds.append(InboundMessage.outcome == outcome)
    if q:
        needle = f"%{q.strip()}%"
        conds.append(or_(
            InboundMessage.subject.ilike(needle), InboundMessage.from_addr.ilike(needle),
            InboundMessage.from_name.ilike(needle), InboundMessage.message_id.ilike(needle),
            InboundMessage.visible_text.ilike(needle),
        ))
    with runtime.db.session() as s:
        count_stmt = select(func.count()).select_from(InboundMessage)
        stmt = select(InboundMessage)
        if conds:
            count_stmt = count_stmt.where(*conds)
            stmt = stmt.where(*conds)
        total = int(s.scalar(count_stmt) or 0)
        rows = s.scalars(
            stmt.order_by(InboundMessage.created_at.desc()).offset(offset).limit(limit)
        ).all()
        items = [serialize_inbound(r) for r in rows]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def list_runs(runtime, *, outcome: str | None = None, status: str | None = None,
              q: str = "", limit: int = 50, offset: int = 0) -> dict:
    limit = max(1, min(200, int(limit)))
    offset = max(0, int(offset))
    conds = []
    if outcome:
        conds.append(AgentRun.outcome == outcome)
    if status:
        conds.append(AgentRun.status == status)
    if q:
        needle = f"%{q.strip()}%"
        conds.append(or_(
            AgentRun.run_id.ilike(needle), AgentRun.file.ilike(needle),
            AgentRun.message_id.ilike(needle), AgentRun.reason.ilike(needle),
            InboundMessage.subject.ilike(needle), InboundMessage.from_addr.ilike(needle),
        ))
    with runtime.db.session() as s:
        base = select(AgentRun, InboundMessage).outerjoin(
            InboundMessage, AgentRun.message_id == InboundMessage.message_id)
        count_stmt = select(func.count()).select_from(AgentRun).outerjoin(
            InboundMessage, AgentRun.message_id == InboundMessage.message_id)
        if conds:
            base = base.where(*conds)
            count_stmt = count_stmt.where(*conds)
        total = int(s.scalar(count_stmt) or 0)
        rows = s.execute(base.order_by(AgentRun.started_at.desc()).offset(offset).limit(limit)).all()
        items = [serialize_run(run, inbound) for run, inbound in rows]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def list_reviews(runtime, *, status: str | None = None, q: str = "",
                 limit: int = 50, offset: int = 0) -> dict:
    limit = max(1, min(200, int(limit)))
    offset = max(0, int(offset))
    conds = []
    if status:
        conds.append(ReviewItem.status == status)
    if q:
        needle = f"%{q.strip()}%"
        conds.append(or_(
            ReviewItem.file.ilike(needle), ReviewItem.reason.ilike(needle),
            ReviewItem.message_id.ilike(needle),
        ))
    with runtime.db.session() as s:
        count_stmt = select(func.count()).select_from(ReviewItem)
        stmt = select(ReviewItem)
        if conds:
            count_stmt = count_stmt.where(*conds)
            stmt = stmt.where(*conds)
        total = int(s.scalar(count_stmt) or 0)
        rows = s.scalars(
            stmt.order_by(ReviewItem.created_at.desc()).offset(offset).limit(limit)
        ).all()
        pending = int(s.scalar(
            select(func.count()).select_from(ReviewItem).where(ReviewItem.status == "pending")
        ) or 0)
        items = [serialize_review(r) for r in rows]
    return {"items": items, "total": total, "limit": limit, "offset": offset, "pending": pending}


def get_review(runtime, review_id: str) -> ReviewItem | None:
    with runtime.db.session() as s:
        return s.get(ReviewItem, review_id)


def _record_review_action(runtime, review_id: str, action: str, actor: str,
                          note: str = "", payload: dict | None = None) -> None:
    with runtime.db.write_lock, runtime.db.session() as s:
        s.add(ReviewAction(id=uuid.uuid4().hex[:16], review_id=review_id, action=action,
                           actor=(actor or "")[:200], note=(note or "")[:2000],
                           payload=payload or {}, created_at=datetime.now(timezone.utc)))


def serialize_review_action(row: ReviewAction) -> dict:
    return {"id": row.id, "review_id": row.review_id, "action": row.action,
            "actor": row.actor or "", "note": row.note or "", "payload": row.payload or {},
            "created_at": _iso(row.created_at)}


def list_review_actions(runtime, review_id: str) -> list[dict]:
    with runtime.db.session() as s:
        rows = s.scalars(select(ReviewAction).where(ReviewAction.review_id == review_id)
                         .order_by(ReviewAction.created_at, ReviewAction.id)).all()
        return [serialize_review_action(r) for r in rows]


def _clean_draft(draft: dict | None) -> dict:
    """Validate operator edits before they are stored and later applied on approval."""
    if not isinstance(draft, dict):
        raise ReviewInvalid("draft must be an object")
    unknown = set(draft) - {"reply_body", "slot_start", "slot_end"}
    if unknown:
        raise ReviewInvalid(f"draft has unexpected fields: {sorted(unknown)}")
    out: dict = {}
    body = draft.get("reply_body")
    if body not in (None, ""):
        if not isinstance(body, str) or len(body) > 8000:
            raise ReviewInvalid("reply_body must be a string of at most 8000 characters")
        out["reply_body"] = body.strip()
    raw_start, raw_end = draft.get("slot_start"), draft.get("slot_end")
    if (raw_start is None) != (raw_end is None):
        raise ReviewInvalid("slot_start and slot_end must be provided together")
    if raw_start is not None:
        try:
            start = datetime.fromisoformat(str(raw_start))
            end = datetime.fromisoformat(str(raw_end))
        except ValueError:
            raise ReviewInvalid("slot times must be ISO 8601 datetimes") from None
        if start.tzinfo is None or end.tzinfo is None:
            raise ReviewInvalid("slot times must include a timezone")
        if end <= start:
            raise ReviewInvalid("the slot must end after it starts")
        out["slot_start"], out["slot_end"] = start.isoformat(), end.isoformat()
    if not out:
        raise ReviewInvalid("there is nothing to modify")
    return out


def modify_review(runtime, review_id: str, actor: str, draft: dict,
                  note: str = "") -> dict:
    """Store an operator's edit (reply body and/or slot) to apply on approval."""
    row = get_review(runtime, review_id)
    if row is None:
        raise ReviewNotFound("review item not found")
    if row.status != "pending":
        raise ReviewConflict(f"review item is already {row.status}")
    clean = _clean_draft(draft)
    with runtime.db.write_lock, runtime.db.session() as s:
        cur = s.get(ReviewItem, review_id)
        if cur is None:
            raise ReviewNotFound("review item not found")
        if cur.status != "pending":
            raise ReviewConflict(f"review item is already {cur.status}")
        cur.draft = clean
    _record_review_action(runtime, review_id, "modify", actor, note, {"draft": clean})
    _control(runtime, "review_modify", actor, review_id=review_id,
             fields=sorted(clean))
    return {"review": serialize_review(get_review(runtime, review_id), full=True)}


def comment_review(runtime, review_id: str, actor: str, note: str) -> dict:
    """Attach a comment without changing the decision."""
    if get_review(runtime, review_id) is None:
        raise ReviewNotFound("review item not found")
    text = (note or "").strip()
    if not text:
        raise ReviewInvalid("a comment is required")
    _record_review_action(runtime, review_id, "comment", actor, text)
    _control(runtime, "review_comment", actor, review_id=review_id)
    row = get_review(runtime, review_id)
    return {"review": serialize_review(row, full=True),
            "actions": list_review_actions(runtime, review_id)}


def escalate_review(runtime, review_id: str, actor: str, note: str = "") -> dict:
    """Hand a held item to a higher authority; it leaves the pending queue."""
    row = get_review(runtime, review_id)
    if row is None:
        raise ReviewNotFound("review item not found")
    if row.status != "pending":
        raise ReviewConflict(f"review item is already {row.status}")
    now = datetime.now(timezone.utc)
    with runtime.db.write_lock, runtime.db.session() as s:
        cur = s.get(ReviewItem, review_id)
        if cur is None:
            raise ReviewNotFound("review item not found")
        if cur.status != "pending":
            raise ReviewConflict(f"review item is already {cur.status}")
        cur.status = "escalated"
        cur.reviewed_by = actor[:200]
        cur.reviewed_at = now
        if note:
            cur.note = note[:2000]
    _record_review_action(runtime, review_id, "escalate", actor, note)
    _control(runtime, "review_escalate", actor, review_id=review_id)
    return {"review": serialize_review(get_review(runtime, review_id), full=True)}


def approve_review(runtime, review_id: str, actor: str, note: str = "") -> dict:
    row = get_review(runtime, review_id)
    if row is None:
        raise ReviewNotFound("review item not found")
    if row.status != "pending":
        raise ReviewConflict(f"review item is already {row.status}")
    status = agent_status(runtime)
    if status["kill_active"] or status["state"] == "paused":
        raise AgentConflict("The agent is paused or killed. Resume it before approving held mail.")
    try:
        raw = base64.b64decode(row.raw_email_b64 or "")
    except Exception:  # noqa: BLE001
        raw = b""
    if not raw.strip():
        raise ReviewConflict("held message has no stored email content")

    with runtime.db.session() as s:
        inbound = s.scalars(
            select(InboundMessage).where(InboundMessage.message_id == row.message_id)
        ).first()
    approval = {"review_id": row.id, "by": actor, "draft": row.draft or {}}
    if inbound is not None:
        res = process_inbound(runtime, inbound.id, approval=approval)
    else:
        runner = runtime.make_runner()
        res = runner.process_bytes(raw, row.file or "message.eml", approval=approval)
    if res is None:
        raise ReviewConflict("held message could not be processed")

    resolved = res.outcome in (Outcome.BOOKED, Outcome.REPLIED_NO_SLOT, Outcome.FILED)
    now = datetime.now(timezone.utc)
    with runtime.db.write_lock, runtime.db.session() as s:
        cur = s.get(ReviewItem, review_id)
        if cur is None:
            raise ReviewNotFound("review item not found")
        cur.reviewed_by = actor[:200]
        if note:
            cur.note = note[:2000]
        cur.resolution_run_id = res.run_id
        cur.resolution_outcome = res.outcome
        if resolved:
            cur.status = "approved"
            cur.reviewed_at = now
        else:
            cur.reviewed_at = None
            # A failed approval attempt may have created another pending review for the
            # same message from the new run; keep the original item as the single record.
            dupes = s.scalars(
                select(ReviewItem).where(
                    ReviewItem.run_id == res.run_id, ReviewItem.id != review_id,
                    ReviewItem.status == "pending",
                )
            ).all()
            for d in dupes:
                s.delete(d)
    _control(runtime, "review_approve", actor, review_id=review_id, resolved=resolved,
             outcome=res.outcome, run_id=res.run_id)
    _record_review_action(runtime, review_id, "approve", actor, note,
                          {"resolved": resolved, "outcome": res.outcome,
                           "run_id": res.run_id})
    updated = get_review(runtime, review_id)
    return {
        "review": serialize_review(updated, full=True),
        "resolved": resolved,
        "result": {"run_id": res.run_id, "outcome": res.outcome, "reason": res.reason,
                   "status": updated.status if updated else ""},
    }


def reject_review(runtime, review_id: str, actor: str, note: str = "") -> dict:
    row = get_review(runtime, review_id)
    if row is None:
        raise ReviewNotFound("review item not found")
    if row.status != "pending":
        raise ReviewConflict(f"review item is already {row.status}")
    now = datetime.now(timezone.utc)
    with runtime.db.write_lock, runtime.db.session() as s:
        cur = s.get(ReviewItem, review_id)
        if cur is None:
            raise ReviewNotFound("review item not found")
        cur.status = "rejected"
        cur.reviewed_at = now
        cur.reviewed_by = actor[:200]
        if note:
            cur.note = note[:2000]
        inbound = s.scalars(
            select(InboundMessage).where(InboundMessage.message_id == cur.message_id)
        ).first()
        if inbound is not None and inbound.status == "held":
            inbound.status = "rejected"
            inbound.updated_at = now
    _control(runtime, "review_reject", actor, review_id=review_id)
    _record_review_action(runtime, review_id, "reject", actor, note)
    updated = get_review(runtime, review_id)
    return {"review": serialize_review(updated, full=True)}
