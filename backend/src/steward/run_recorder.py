"""Persist execution runs and traces to the database (used with DatabaseAuditLog)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select

from .db.engine import Database
from .db.models import AgentRun

log = logging.getLogger("steward.runs")


class DatabaseRunRecorder:
    """Called by Runner at run start and finish. Keeps `agent_runs` in sync."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def start(self, run_id: str, file: str, llm: str, model: str) -> None:
        try:
            with self.db.write_lock, self.db.session() as s:
                if s.get(AgentRun, run_id) is None:
                    s.add(AgentRun(run_id=run_id, file=file, llm=llm, model=model,
                                   status="running", outcome="running",
                                   started_at=datetime.now(timezone.utc)))
        except Exception:  # noqa: BLE001
            log.exception("could not record run start %s", run_id)

    def finish(self, res, trace_doc: dict) -> None:
        status = "completed"
        if res.outcome == "halted":
            status = "halted"
        elif res.outcome == "failed":
            status = "failed"
        try:
            with self.db.write_lock, self.db.session() as s:
                row = s.get(AgentRun, res.run_id)
                if row is None:
                    row = AgentRun(run_id=res.run_id, file=res.file,
                                   llm=trace_doc.get("llm", ""), model=trace_doc.get("model", ""),
                                   started_at=datetime.now(timezone.utc))
                    s.add(row)
                row.file = res.file
                row.message_id = res.message_id
                row.outcome = res.outcome
                row.reason = res.reason
                row.steps = res.steps
                row.input_tokens = res.usage.input_tokens
                row.output_tokens = res.usage.output_tokens
                row.cost_usd = res.cost_usd
                row.flags = [f.to_dict() for f in res.flags]
                row.status = status
                row.error = res.reason if res.outcome == "failed" else None
                row.trace = trace_doc
                row.trace_sha256 = (trace_doc.get("integrity") or {}).get("sha256")
                row.finished_at = datetime.now(timezone.utc)
        except Exception:  # noqa: BLE001
            log.exception("could not record run finish %s", res.run_id)

    def fail_stale_running(self, older_than_seconds: int = 900) -> int:
        """Mark runs abandoned by a crashed serverless invocation as failed."""
        from datetime import timedelta
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=older_than_seconds)
        with self.db.write_lock, self.db.session() as s:
            rows = s.scalars(select(AgentRun).where(AgentRun.status == "running")).all()
            n = 0
            for row in rows:
                started = row.started_at
                if started and started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                if started and started < cutoff:
                    row.status = "failed"
                    row.outcome = "failed"
                    row.error = "run abandoned (serverless timeout)"
                    row.finished_at = datetime.now(timezone.utc)
                    n += 1
            return n
