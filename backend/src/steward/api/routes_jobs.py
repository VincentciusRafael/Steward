"""Queue visibility and operator controls (tick / retry)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from .. import jobs
from ..runtime import Runtime
from .core import ApiError, Principal, audit_control, get_rt, require_operator, require_principal

router = APIRouter(prefix="/jobs", tags=["jobs"])

STATUSES = ("pending", "running", "completed", "dead")


@router.get("")
def list_jobs(status: str | None = Query(default=None, max_length=20),
              limit: int = Query(default=50, ge=1, le=200),
              offset: int = Query(default=0, ge=0),
              who: Principal = Depends(require_principal),
              rt: Runtime = Depends(get_rt)) -> dict:
    if status and status not in STATUSES:
        raise ApiError(422, "invalid_status",
                       f"status must be one of {', '.join(STATUSES)}.")
    out = rt.queue.list(status=status or None, limit=limit, offset=offset)
    out["stats"] = rt.queue.stats()
    return out


@router.post("/tick")
def tick_jobs(who: Principal = Depends(require_operator),
              rt: Runtime = Depends(get_rt)) -> dict:
    result = jobs.tick(rt)
    stats = rt.queue.stats()
    audit_control(rt, "queue_tick", who.actor, processed=result.get("count", 0),
                  published=result.get("published", 0))
    return {"result": result, "queue": stats}


@router.post("/{job_id}/retry")
def retry_job(job_id: str, who: Principal = Depends(require_operator),
              rt: Runtime = Depends(get_rt)) -> dict:
    job = rt.queue.get(job_id)
    if job is None:
        raise ApiError(404, "job_not_found", "Queue job not found.")
    if job["status"] == "running":
        raise ApiError(409, "job_running", "This job is currently running; wait for it to finish.")
    if job["status"] == "completed":
        raise ApiError(409, "job_completed", "This job already completed successfully.")
    if job["status"] == "pending" and job.get("attempts", 0) == 0 and job.get("last_error") is None:
        # Already waiting its turn; just nudge the queue.
        pass
    else:
        rt.queue.retry(job_id)
    result = jobs.kick(rt)
    fresh = rt.queue.get(job_id)
    audit_control(rt, "job_retry", who.actor, job_id=job_id, type=job.get("type"))
    return {"job": fresh, "kick": result}
