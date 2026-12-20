"""Vercel Queues push subscriber for Steward background jobs.

Deployment entrypoint: `[[tool.vercel.subscribers]] entrypoint = "worker"` in
`backend/pyproject.toml`. The handler is registered at import time by the
`@subscribe` decorator below. Locally, `python -m steward.worker` polls the
database-backed queue instead (used when `QUEUE_MODE=local`).
"""
from __future__ import annotations

import logging
import time

log = logging.getLogger("steward.worker")
TOPIC = "steward-jobs"


def _handle_job_id(runtime, job_id: str) -> dict:
    from .db.queue import JobNotDue
    from .jobs import run_job_by_id

    try:
        result = run_job_by_id(runtime, job_id)
    except JobNotDue as e:
        result = {"job_id": job_id, "status": "pending", "error": "job not due",
                  "retry_after": e.retry_after}
    return result


def _retry_delay(result: dict) -> int | None:
    """Return seconds to wait before redelivery, or None when the delivery is done."""
    if result.get("skipped") or result.get("status") == "completed":
        return None
    if result.get("deferred"):
        return max(1, int(result.get("retry_after") or 15))
    if result.get("status") == "pending":
        return max(1, int(result.get("retry_after") or 15))
    return None  # dead-lettered: acknowledge so the queue does not redeliver forever


try:  # optional dependency outside Vercel
    from vercel.queue import Message, RetryAfter, subscribe

    @subscribe(topic=TOPIC)
    def handle_steward_job(message: Message) -> dict:
        payload = message.payload if isinstance(message.payload, dict) else {}
        job_id = str(payload.get("job_id") or "")
        if not job_id:
            log.warning("ignoring queue message without job_id")
            return {"skipped": True}
        from .runtime import get_runtime
        result = _handle_job_id(get_runtime(), job_id)
        delay = _retry_delay(result)
        if delay is not None:
            raise RetryAfter(delay=delay, reason=str(result.get("error") or "retry")[:200])
        return result
except Exception:  # pragma: no cover - package missing or import-time conflict
    handle_steward_job = None  # type: ignore[assignment]


def drain_local(limit: int = 100, interval: float = 0.0) -> int:
    """Poll and run due DB-queued jobs (local/self-hosted worker loop)."""
    from .jobs import run_due_jobs
    from .runtime import get_runtime

    runtime = get_runtime()
    done = 0
    while done < limit:
        out = run_due_jobs(runtime, limit=min(20, limit - done))
        if not out["count"]:
            break
        done += out["count"]
        if interval:
            time.sleep(interval)
    return done


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - CLI glue
    import argparse
    ap = argparse.ArgumentParser(prog="steward-worker",
                                 description="Drain Steward's database-backed job queue.")
    ap.add_argument("--loop", action="store_true", help="keep polling for new jobs")
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--limit", type=int, default=100)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    if not args.loop:
        print(f"processed {drain_local(args.limit)} job(s)")
        return 0
    print("Steward worker polling. Ctrl-C to stop.")
    try:
        while True:
            drain_local(args.limit)
            time.sleep(max(0.2, args.interval))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
