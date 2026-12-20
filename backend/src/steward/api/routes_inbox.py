"""Email inbox endpoints: list, detail, ingest and retry processing."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from .. import agent_service, jobs
from ..agent_service import ReviewConflict
from ..db.models import AgentRun, InboundMessage, ReviewItem
from ..runtime import Runtime
from .core import ApiError, Principal, audit_control, get_rt, require_operator, require_principal
from .ingest import decode_ingest, ingest_response
from .schemas import IngestIn
from .serializers import outbox_out
from ..db.models import OutboxMessage

router = APIRouter(prefix="/inbox", tags=["inbox"])


@router.get("")
def list_inbox(status: str | None = Query(default=None, max_length=30),
               outcome: str | None = Query(default=None, max_length=40),
               q: str = Query(default="", max_length=200),
               limit: int = Query(default=50, ge=1, le=200),
               offset: int = Query(default=0, ge=0),
               who: Principal = Depends(require_principal),
               rt: Runtime = Depends(get_rt)) -> dict:
    out = agent_service.list_inbound(rt, status=status or None, outcome=outcome or None,
                                     q=q, limit=limit, offset=offset)
    with rt.db.session() as s:
        rows = s.execute(
            select(InboundMessage.status, func.count()).group_by(InboundMessage.status)
        ).all()
        out["counts"] = {str(k): int(v) for k, v in rows}
    return out


@router.get("/{inbound_id}")
def get_inbox_item(inbound_id: str, who: Principal = Depends(require_principal),
                   rt: Runtime = Depends(get_rt)) -> dict:
    with rt.db.session() as s:
        row = s.get(InboundMessage, inbound_id)
        if row is None:
            raise ApiError(404, "message_not_found", "Inbound message not found.")
        run = s.get(AgentRun, row.run_id) if row.run_id else None
        review = s.scalars(
            select(ReviewItem).where(ReviewItem.message_id == row.message_id)
            .order_by(ReviewItem.created_at.desc())
        ).first()
        outbox = s.scalars(
            select(OutboxMessage).where(OutboxMessage.run_id == row.run_id)
            .order_by(OutboxMessage.created_at)
        ).all() if row.run_id else []
        return {
            "message": agent_service.serialize_inbound(row, full=True),
            "run": agent_service.serialize_run(run, row) if run else None,
            "review": agent_service.serialize_review(review, full=True) if review else None,
            "outbox": [outbox_out(o) for o in outbox],
        }


@router.post("/ingest")
def ingest(payload: IngestIn, who: Principal = Depends(require_operator),
           rt: Runtime = Depends(get_rt)) -> Response:
    raw, filename, process_now = decode_ingest(payload)
    status_code, body = ingest_response(rt, raw, filename, process_now=process_now)
    if not body.get("duplicate"):
        audit_control(rt, "inbox_ingest", who.actor, inbound_id=body["id"],
                      filename=filename, process_now=process_now)
    return JSONResponse(status_code=status_code, content=body)


@router.post("/{inbound_id}/process")
def process_message(inbound_id: str, who: Principal = Depends(require_operator),
                    rt: Runtime = Depends(get_rt)) -> dict:
    row = agent_service.get_inbound(rt, inbound_id)
    if row is None:
        raise ApiError(404, "message_not_found", "Inbound message not found.")
    if row.status == "held":
        raise ApiError(409, "held_requires_approval",
                       "Held messages must be approved or rejected in the Human Review queue.")
    if row.status == "processing":
        raise ApiError(409, "already_processing", "This message is already being processed.")
    if row.status not in ("queued", "failed", "halted"):
        raise ApiError(409, "not_reprocessable",
                       f"This message is already {row.status} and cannot be processed again.")
    job = jobs.enqueue_process_email(rt, inbound_id, force_new=True)
    fresh_job = rt.queue.get(job["id"]) or job
    fresh_row = agent_service.get_inbound(rt, inbound_id)
    audit_control(rt, "inbox_process", who.actor, inbound_id=inbound_id, job_id=job["id"])
    return {
        "inbound": agent_service.serialize_inbound(fresh_row, full=True) if fresh_row else None,
        "job": fresh_job,
    }
