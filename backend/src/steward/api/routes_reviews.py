"""Human review queue endpoints: list, detail, approve and reject."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from .. import agent_service
from ..agent_service import AgentConflict, ReviewConflict, ReviewNotFound
from ..db.models import AgentRun, InboundMessage
from ..runtime import Runtime
from .core import ApiError, Principal, get_rt, require_operator, require_principal
from .schemas import ReviewActionIn

router = APIRouter(prefix="/reviews", tags=["reviews"])


@router.get("")
def list_reviews(status: str | None = Query(default=None, max_length=30),
                 q: str = Query(default="", max_length=200),
                 limit: int = Query(default=50, ge=1, le=200),
                 offset: int = Query(default=0, ge=0),
                 who: Principal = Depends(require_principal),
                 rt: Runtime = Depends(get_rt)) -> dict:
    return agent_service.list_reviews(rt, status=status or None, q=q, limit=limit,
                                      offset=offset)


@router.get("/{review_id}")
def get_review(review_id: str, who: Principal = Depends(require_principal),
               rt: Runtime = Depends(get_rt)) -> dict:
    with rt.db.session() as s:
        row = agent_service.get_review(rt, review_id)
        if row is None:
            raise ApiError(404, "review_not_found", "Review item not found.")
        inbound = s.scalars(
            select(InboundMessage).where(InboundMessage.message_id == row.message_id)
        ).first() if row.message_id else None
        run = s.get(AgentRun, row.run_id)
        resolution_run = s.get(AgentRun, row.resolution_run_id) if row.resolution_run_id else None
        return {
            "review": agent_service.serialize_review(row, full=True),
            "inbound": agent_service.serialize_inbound(inbound) if inbound else None,
            "run": agent_service.serialize_run(run, inbound) if run else None,
            "resolution_run": (agent_service.serialize_run(resolution_run, inbound)
                               if resolution_run else None),
        }


@router.post("/{review_id}/approve")
def approve(review_id: str, payload: ReviewActionIn | None = None,
            who: Principal = Depends(require_operator),
            rt: Runtime = Depends(get_rt)) -> dict:
    note = (payload.note if payload is not None else "") or ""
    try:
        return agent_service.approve_review(rt, review_id, who.actor, note=note)
    except ReviewNotFound as e:
        raise ApiError(404, "review_not_found", str(e)) from None
    except AgentConflict as e:
        raise ApiError(409, "agent_conflict", str(e)) from None
    except ReviewConflict as e:
        raise ApiError(409, "review_conflict", str(e)) from None


@router.post("/{review_id}/reject")
def reject(review_id: str, payload: ReviewActionIn | None = None,
           who: Principal = Depends(require_operator),
           rt: Runtime = Depends(get_rt)) -> dict:
    note = (payload.note if payload is not None else "") or ""
    try:
        return agent_service.reject_review(rt, review_id, who.actor, note=note)
    except ReviewNotFound as e:
        raise ApiError(404, "review_not_found", str(e)) from None
    except ReviewConflict as e:
        raise ApiError(409, "review_conflict", str(e)) from None
