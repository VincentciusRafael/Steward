"""Durable job queue orchestration: enqueue, dispatch, execute, retry and cron ticks.

Local mode drains jobs in-process (when `inline_jobs` is on) or via `run_due_jobs`.
Vercel mode hands job ids to Vercel Queues (or Vercel Workflows when enabled); the
`worker.py` subscriber calls `run_job_by_id`. Every execution claims the DB row first,
so duplicate deliveries and overlapping workers cannot process the same job twice.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from .agent_service import process_inbound
from .config import Config
from .db.queue import (STATUS_COMPLETED, STATUS_DEAD, STATUS_PENDING, STATUS_RUNNING,
                       JobNotDue, JobPermanent, JobRetryable)
from .models import Outcome
from .settings_service import get_agent_state

log = logging.getLogger("steward.jobs")

DEFER_SECONDS = 15.0


# ---------------------------------------------------------------------------
# Enqueue helpers
# ---------------------------------------------------------------------------
def enqueue_job(runtime, job_type: str, payload: dict | None = None, *,
                idempotency_key: str | None = None, delay_seconds: float = 0.0,
                max_attempts: int = 5) -> dict:
    job = runtime.queue.enqueue(job_type, payload or {}, idempotency_key=idempotency_key,
                                delay_seconds=delay_seconds, max_attempts=max_attempts)
    if job["status"] != STATUS_PENDING or job.get("published_at") is not None:
        return job
    if runtime.inline_processing:
        try:
            run_job_by_id(runtime, job["id"])
        except JobNotDue:
            pass
        return runtime.queue.get(job["id"]) or job
    if runtime.cfg.queue_mode == "vercel":
        dispatch_external(runtime, job)
        return runtime.queue.get(job["id"]) or job
    return job


def enqueue_process_email(runtime, inbound_id: str, *, approval: dict | None = None,
                          force_new: bool = False) -> dict:
    if approval:
        key = f"process-email:{inbound_id}:approval:{approval.get('review_id', 'manual')}"
    elif force_new:
        key = f"process-email:{inbound_id}:retry:{uuid.uuid4().hex[:8]}"
    else:
        key = f"process-email:{inbound_id}"
    payload = {"inbound_id": inbound_id}
    if approval:
        payload["approval"] = {"review_id": approval.get("review_id"), "by": approval.get("by")}
    return enqueue_job(runtime, "process_email", payload, idempotency_key=key)


# ---------------------------------------------------------------------------
# External queue / workflow adapters
# ---------------------------------------------------------------------------
def publish_queue(runtime, job: dict) -> str:
    """Publish a job id to Vercel Queues. Returns the remote message id (may be empty)."""
    from vercel.queue import send  # lazy: optional outside Vercel
    message_id = send(
        runtime.cfg.queue_topic, {"job_id": job["id"]},
        idempotency_key=job.get("idempotency_key") or job["id"],
    )
    return str(message_id) if message_id else "published"


def start_workflow(runtime, job: dict) -> str:
    """Start the durable Vercel Workflow for a job. Returns the workflow run id."""
    from vercel.workflow import start
    from .workflows import process_email_workflow
    run = start(process_email_workflow, job["id"])
    return str(getattr(run, "id", None) or getattr(run, "run_id", None) or "workflow")


def dispatch_external(runtime, job: dict) -> bool:
    """Hand a due pending job to Vercel Queues or Workflows. Never raises."""
    try:
        if runtime.cfg.workflows_enabled:
            remote_id = start_workflow(runtime, job)
        else:
            remote_id = publish_queue(runtime, job)
        runtime.queue.mark_published(job["id"], remote_id)
        return True
    except Exception as e:  # noqa: BLE001 - cron tick / next enqueue retries publishing
        log.warning("could not dispatch job %s to Vercel (%s: %s)",
                    job["id"], type(e).__name__, str(e)[:200])
        return False


def publish_pending(runtime, *, limit: int = 20) -> int:
    published = 0
    for job in runtime.queue.pending_unpublished(limit=limit):
        if dispatch_external(runtime, job):
            published += 1
    return published


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------
def _job_process_email(runtime, payload: dict) -> dict:
    inbound_id = payload.get("inbound_id")
    if not inbound_id:
        raise JobPermanent("process_email job has no inbound_id")
    res = process_inbound(runtime, inbound_id)
    if res is None:
        raise JobPermanent(f"inbound message {inbound_id} not found")
    result = {"run_id": res.run_id, "outcome": res.outcome, "reason": res.reason}
    if res.outcome in (Outcome.FAILED, Outcome.HALTED):
        raise JobRetryable(f"processing {res.outcome}: {res.reason}")
    return result


JOB_HANDLERS = {
    "process_email": _job_process_email,
}


def _execute_claimed(runtime, job: dict) -> dict:
    job_id = job["id"]
    # Paused or killed agents never start work: put the job back without burning an attempt.
    if runtime.kill.is_active() or get_agent_state(runtime.db) in ("paused", "killed"):
        runtime.queue.defer(job_id, DEFER_SECONDS)
        return {"job_id": job_id, "status": "deferred", "deferred": True,
                "retry_after": DEFER_SECONDS}
    handler = JOB_HANDLERS.get(job.get("type", ""))
    if handler is None:
        runtime.queue.fail(job_id, f"unknown job type {job.get('type')!r}", retry=False)
        return {"job_id": job_id, "status": STATUS_DEAD, "error": "unknown job type"}
    try:
        result = handler(runtime, job.get("payload") or {})
    except JobRetryable as e:
        row = runtime.queue.fail(job_id, str(e), retry_after=e.retry_after, retry=True)
        return {"job_id": job_id, "status": row["status"] if row else STATUS_DEAD,
                "error": str(e), "retry_after": e.retry_after}
    except JobPermanent as e:
        runtime.queue.fail(job_id, str(e), retry=False)
        return {"job_id": job_id, "status": STATUS_DEAD, "error": str(e)}
    except Exception as e:  # noqa: BLE001 - handlers must never crash a worker
        log.exception("job %s (%s) failed", job_id, job.get("type"))
        row = runtime.queue.fail(job_id, f"{type(e).__name__}: {e}", retry=True)
        return {"job_id": job_id, "status": row["status"] if row else STATUS_DEAD,
                "error": f"{type(e).__name__}: {e}"}
    runtime.queue.complete(job_id, result)
    return {"job_id": job_id, "status": STATUS_COMPLETED, "result": result}


def run_job_by_id(runtime, job_id: str) -> dict:
    """Claim and execute one job id (used by Vercel Queue/Workflow deliveries).

    Raises `JobNotDue` when the job is not ready yet, so the caller can ask for a retry.
    """
    job = runtime.queue.claim(job_id)
    if job is None:
        return {"job_id": job_id, "skip": True, "reason": "job not pending"}
    return _execute_claimed(runtime, job)


def run_due_jobs(runtime, *, limit: int = 20) -> dict:
    results: list[dict] = []
    for _ in range(max(0, int(limit))):
        job = runtime.queue.claim_next()
        if job is None:
            break
        result = _execute_claimed(runtime, job)
        results.append(result)
        if result.get("deferred"):
            break
    return {"count": len(results), "processed": results}


# ---------------------------------------------------------------------------
# Cron / resume kicks
# ---------------------------------------------------------------------------
def kick(runtime) -> dict:
    """Nudge pending work after an operator resumes/starts the agent."""
    if runtime.cfg.queue_mode == "vercel":
        return {"published": publish_pending(runtime, limit=20)}
    runtime.queue.make_due_now()
    return run_due_jobs(runtime, limit=20)


def tick(runtime) -> dict:
    """Scheduled sweep: drain local jobs, or (re)publish unpublished jobs on Vercel."""
    if runtime.cfg.queue_mode == "vercel":
        out = {"mode": "vercel", "published": publish_pending(runtime, limit=20)}
    else:
        out = {"mode": "local", **run_due_jobs(runtime, limit=20)}
    out["queue"] = runtime.queue.stats()
    return out
