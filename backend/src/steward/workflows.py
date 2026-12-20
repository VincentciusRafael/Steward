"""Vercel Workflows registry for durable email processing.

`backend/workflows.py` is the deployment entrypoint declared as
`[[tool.vercel.workflows]] entrypoint = "workflows:wf"`; it simply re-exports `wf`.
Local dev/tests don't need the `vercel-workflow` package unless workflows are enabled.
"""
from __future__ import annotations

import asyncio
import logging

log = logging.getLogger("steward.workflows")

try:  # optional dependency outside Vercel
    from vercel.workflow import FatalError, RetryableError, Workflows
except Exception:  # pragma: no cover - exercised only when the package is missing
    Workflows = None  # type: ignore[assignment]
    FatalError = RetryableError = Exception  # type: ignore[assignment,misc]

if Workflows is not None:
    wf = Workflows()

    @wf.step(max_retries=2)
    async def run_steward_job(job_id: str) -> dict:
        """Execute one already-queued Steward job inside a durable workflow step."""
        from .db.queue import JobNotDue
        from .jobs import run_job_by_id
        from .runtime import get_runtime

        runtime = get_runtime()
        try:
            return await asyncio.to_thread(run_job_by_id, runtime, job_id)
        except JobNotDue as e:
            raise RetryableError(f"job {job_id} is not due yet ({e.retry_after:.1f}s)") from e

    @wf.workflow
    async def process_email_workflow(job_id: str) -> dict:
        """Durable workflow wrapping queue execution; DB state stays the source of truth."""
        return await run_steward_job(job_id)
else:  # pragma: no cover
    wf = None

    async def process_email_workflow(job_id: str) -> dict:  # type: ignore[misc]
        raise RuntimeError("vercel-workflow is not installed")
