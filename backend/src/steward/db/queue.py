"""Database-backed job queue: idempotent enqueue, leases, retries and dead-lettering.

On Vercel the same rows are also published to Vercel Queues (see `steward.jobs`) and the
`worker.py` subscriber drives `run_job_by_id`. Locally, `DatabaseJobQueue` itself is the
queue and `run_due_jobs` / `steward worker` drains it.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from .engine import Database
from .models import QueueJob, ensure_utc, utcnow

log = logging.getLogger("steward.queue")

STATUS_PENDING = "pending"
STATUS_RUNNING = "running"
STATUS_COMPLETED = "completed"
STATUS_DEAD = "dead"


class JobNotDue(Exception):
    def __init__(self, retry_after: float) -> None:
        super().__init__(f"job not due for {retry_after:.1f}s")
        self.retry_after = max(0.0, float(retry_after))


class JobRetryable(Exception):
    """Raised by job handlers for transient failures; the queue retries with backoff."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class JobPermanent(Exception):
    """Raised when retrying cannot help; the job goes straight to dead-letter."""


def serialize_job(row: QueueJob) -> dict:
    def iso(dt: datetime | None) -> str | None:
        dt = ensure_utc(dt)
        return dt.isoformat() if dt else None
    return {
        "id": row.id, "type": row.type, "payload": row.payload or {},
        "idempotency_key": row.idempotency_key, "status": row.status,
        "attempts": row.attempts, "max_attempts": row.max_attempts,
        "run_after": iso(row.run_after), "last_error": row.last_error,
        "result": row.result, "published_at": iso(row.published_at),
        "remote_id": row.remote_id, "created_at": iso(row.created_at),
        "updated_at": iso(row.updated_at), "started_at": iso(row.started_at),
        "finished_at": iso(row.finished_at),
    }


class DatabaseJobQueue:
    def __init__(self, db: Database, *, backoff_base_sec: float = 30.0,
                 visibility_timeout_sec: int = 900) -> None:
        self.db = db
        self.backoff_base_sec = backoff_base_sec
        self.visibility_timeout_sec = visibility_timeout_sec

    def _recover_stale(self, s, now: datetime) -> None:
        cutoff = now - timedelta(seconds=self.visibility_timeout_sec)
        rows = s.scalars(select(QueueJob).where(QueueJob.status == STATUS_RUNNING)).all()
        for row in rows:
            started = ensure_utc(row.started_at)
            if started is not None and started < cutoff:
                row.last_error = row.last_error or "worker lease expired"
                if row.attempts >= row.max_attempts:
                    row.status = STATUS_DEAD
                    row.finished_at = now
                else:
                    row.status = STATUS_PENDING
                    row.run_after = now
                row.updated_at = now
                row.started_at = None

    def enqueue(self, job_type: str, payload: dict | None = None, *,
                idempotency_key: str | None = None, delay_seconds: float = 0.0,
                max_attempts: int = 5) -> dict:
        now = datetime.now(timezone.utc)
        job_id = uuid.uuid4().hex
        try:
            with self.db.write_lock, self.db.session() as s:
                if idempotency_key:
                    existing = s.scalars(
                        select(QueueJob).where(QueueJob.idempotency_key == idempotency_key)
                    ).first()
                    if existing is not None:
                        return serialize_job(existing)
                row = QueueJob(
                    id=job_id, type=job_type, payload=payload or {},
                    idempotency_key=idempotency_key, status=STATUS_PENDING, attempts=0,
                    max_attempts=max(1, int(max_attempts)),
                    run_after=now + timedelta(seconds=max(0.0, float(delay_seconds))),
                    created_at=now, updated_at=now,
                )
                s.add(row)
                s.flush()
                return serialize_job(row)
        except IntegrityError:
            # Another instance inserted the same idempotency key first.
            if idempotency_key:
                with self.db.session() as s:
                    existing = s.scalars(
                        select(QueueJob).where(QueueJob.idempotency_key == idempotency_key)
                    ).first()
                    if existing is not None:
                        return serialize_job(existing)
            raise

    def get(self, job_id: str) -> dict | None:
        with self.db.session() as s:
            row = s.get(QueueJob, job_id)
            return serialize_job(row) if row else None

    def list(self, *, status: str | None = None, limit: int = 50, offset: int = 0) -> dict:
        with self.db.session() as s:
            stmt = select(QueueJob)
            count_stmt = select(func.count()).select_from(QueueJob)
            if status:
                stmt = stmt.where(QueueJob.status == status)
                count_stmt = count_stmt.where(QueueJob.status == status)
            total = int(s.scalar(count_stmt) or 0)
            rows = s.scalars(stmt.order_by(QueueJob.created_at.desc()).offset(offset).limit(limit)).all()
            return {"items": [serialize_job(r) for r in rows], "total": total,
                    "limit": limit, "offset": offset}

    def claim_next(self, *, job_types: list[str] | None = None,
                   worker_id: str = "worker") -> dict | None:
        now = datetime.now(timezone.utc)
        with self.db.write_lock, self.db.session() as s:
            self._recover_stale(s, now)
            stmt = select(QueueJob).where(
                QueueJob.status == STATUS_PENDING, QueueJob.run_after <= now
            )
            if job_types:
                stmt = stmt.where(QueueJob.type.in_(job_types))
            stmt = stmt.order_by(QueueJob.created_at).limit(1)
            if not self.db.is_sqlite:
                stmt = stmt.with_for_update(skip_locked=True)
            row = s.execute(stmt).scalars().first()
            if row is None:
                return None
            if row.attempts >= row.max_attempts:
                row.status = STATUS_DEAD
                row.last_error = row.last_error or "max attempts reached"
                row.finished_at = now
                row.updated_at = now
                return None
            row.status = STATUS_RUNNING
            row.attempts += 1
            row.started_at = now
            row.updated_at = now
            log.debug("worker %s claimed job %s (%s)", worker_id, row.id, row.type)
            return serialize_job(row)

    def claim(self, job_id: str) -> dict | None:
        """Claim one specific job (Vercel Queue / Workflow delivery)."""
        now = datetime.now(timezone.utc)
        with self.db.write_lock, self.db.session() as s:
            self._recover_stale(s, now)
            row = s.get(QueueJob, job_id)
            if row is None:
                return None
            if row.status in (STATUS_COMPLETED, STATUS_DEAD, "cancelled"):
                return None
            if row.status == STATUS_RUNNING:
                raise JobNotDue(5.0)
            run_after = ensure_utc(row.run_after) or now
            if run_after > now:
                raise JobNotDue((run_after - now).total_seconds())
            if row.attempts >= row.max_attempts:
                row.status = STATUS_DEAD
                row.last_error = row.last_error or "max attempts reached"
                row.finished_at = now
                row.updated_at = now
                return None
            row.status = STATUS_RUNNING
            row.attempts += 1
            row.started_at = now
            row.updated_at = now
            return serialize_job(row)

    def defer(self, job_id: str, delay_seconds: float = 30.0) -> dict | None:
        """Put a claimed job back to pending without consuming an attempt (e.g. paused agent)."""
        now = datetime.now(timezone.utc)
        with self.db.write_lock, self.db.session() as s:
            row = s.get(QueueJob, job_id)
            if row is None:
                return None
            row.status = STATUS_PENDING
            row.attempts = max(0, row.attempts - 1)
            row.run_after = now + timedelta(seconds=max(0.0, float(delay_seconds)))
            row.started_at = None
            row.published_at = None
            row.remote_id = None
            row.updated_at = now
            return serialize_job(row)

    def complete(self, job_id: str, result: dict | None = None) -> dict | None:
        now = datetime.now(timezone.utc)
        with self.db.write_lock, self.db.session() as s:
            row = s.get(QueueJob, job_id)
            if row is None:
                return None
            row.status = STATUS_COMPLETED
            row.result = result or {}
            row.last_error = None
            row.finished_at = now
            row.updated_at = now
            return serialize_job(row)

    def fail(self, job_id: str, error: str, *, retry_after: float | None = None,
             retry: bool = True) -> dict | None:
        now = datetime.now(timezone.utc)
        with self.db.write_lock, self.db.session() as s:
            row = s.get(QueueJob, job_id)
            if row is None:
                return None
            row.last_error = str(error)[:2000]
            row.updated_at = now
            if not retry or row.attempts >= row.max_attempts:
                row.status = STATUS_DEAD
                row.finished_at = now
                return serialize_job(row)
            delay = retry_after if retry_after is not None else min(
                3600.0, self.backoff_base_sec * (2 ** max(0, row.attempts - 1))
            )
            row.status = STATUS_PENDING
            row.run_after = now + timedelta(seconds=max(0.0, float(delay)))
            row.started_at = None
            row.published_at = None
            row.remote_id = None
            return serialize_job(row)

    def mark_published(self, job_id: str, remote_id: str | None = None) -> None:
        now = datetime.now(timezone.utc)
        with self.db.write_lock, self.db.session() as s:
            row = s.get(QueueJob, job_id)
            if row is None:
                return
            row.published_at = now
            row.remote_id = (remote_id or "")[:200] or None
            row.updated_at = now

    def pending_unpublished(self, *, limit: int = 20) -> list[dict]:
        """Pending, due jobs not yet handed to the external queue (for cron recovery)."""
        now = datetime.now(timezone.utc)
        with self.db.session() as s:
            rows = s.scalars(
                select(QueueJob).where(
                    QueueJob.status == STATUS_PENDING,
                    QueueJob.published_at.is_(None),
                    QueueJob.run_after <= now,
                ).order_by(QueueJob.created_at).limit(limit)
            ).all()
            return [serialize_job(r) for r in rows]

    def retry(self, job_id: str) -> dict | None:
        """Reset a dead (or pending) job so it can be dispatched again."""
        now = datetime.now(timezone.utc)
        with self.db.write_lock, self.db.session() as s:
            row = s.get(QueueJob, job_id)
            if row is None:
                return None
            row.status = STATUS_PENDING
            row.attempts = 0
            row.max_attempts = max(1, int(row.max_attempts or 1))
            row.run_after = now
            row.last_error = None
            row.result = None
            row.started_at = None
            row.finished_at = None
            row.published_at = None
            row.remote_id = None
            row.updated_at = now
            return serialize_job(row)

    def make_due_now(self) -> int:
        """Bring deferred pending jobs forward (used when an operator resumes the agent)."""
        now = datetime.now(timezone.utc)
        with self.db.write_lock, self.db.session() as s:
            rows = s.scalars(select(QueueJob).where(QueueJob.status == STATUS_PENDING)).all()
            n = 0
            for row in rows:
                run_after = ensure_utc(row.run_after)
                if run_after is not None and run_after > now:
                    row.run_after = now
                    row.updated_at = now
                    n += 1
            return n

    def stats(self) -> dict:
        with self.db.session() as s:
            rows = s.execute(select(QueueJob.status, func.count()).group_by(QueueJob.status)).all()
            by = {status: int(n) for status, n in rows}
            now = datetime.now(timezone.utc)
            due = int(s.scalar(
                select(func.count()).select_from(QueueJob).where(
                    QueueJob.status == STATUS_PENDING, QueueJob.run_after <= now)
            ) or 0)
        return {
            "pending": by.get(STATUS_PENDING, 0), "running": by.get(STATUS_RUNNING, 0),
            "completed": by.get(STATUS_COMPLETED, 0), "dead": by.get(STATUS_DEAD, 0),
            "due": due, "total": sum(by.values()),
        }
