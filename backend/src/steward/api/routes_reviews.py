"""Human review queue endpoints: list, detail, approve, reject, modify, comment, escalate."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from .. import agent_service
from ..agent_service import (AgentConflict, ReviewConflict, ReviewInvalid,
                             ReviewNotFound)
from ..db.models import AgentRun, InboundMessage
from ..runtime import Runtime
from .core import ApiError, Principal, get_rt, require_operator, require_principal
from .schemas import ReviewActionIn, ReviewCommentIn, ReviewEscalateIn, ReviewModifyIn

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
            "actions": agent_service.list_review_actions(rt, review_id),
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


def _action_errors(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ReviewNotFound as e:
        raise ApiError(404, "review_not_found", str(e)) from None
    except ReviewInvalid as e:
        raise ApiError(422, "invalid_review", str(e)) from None
    except ReviewConflict as e:
        raise ApiError(409, "review_conflict", str(e)) from None


@router.post("/{review_id}/modify")
def modify(review_id: str, payload: ReviewModifyIn,
           who: Principal = Depends(require_operator),
           rt: Runtime = Depends(get_rt)) -> dict:
    draft = {"reply_body": payload.reply_body,
             "slot_start": payload.slot_start.isoformat() if payload.slot_start else None,
             "slot_end": payload.slot_end.isoformat() if payload.slot_end else None}
    return _action_errors(agent_service.modify_review, rt, review_id, who.actor,
                          draft, note=(payload.note or ""))


@router.post("/{review_id}/comment")
def comment(review_id: str, payload: ReviewCommentIn,
            who: Principal = Depends(require_operator),
            rt: Runtime = Depends(get_rt)) -> dict:
    return _action_errors(agent_service.comment_review, rt, review_id, who.actor,
                          payload.note)


@router.post("/{review_id}/escalate")
def escalate(review_id: str, payload: ReviewEscalateIn | None = None,
             who: Principal = Depends(require_operator),
             rt: Runtime = Depends(get_rt)) -> dict:
    note = (payload.note if payload is not None else "") or ""
    return _action_errors(agent_service.escalate_review, rt, review_id, who.actor,
                          note=note)
