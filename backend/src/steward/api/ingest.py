"""Shared email ingestion helpers used by the inbox and internal endpoints."""
from __future__ import annotations

import base64
import binascii

from fastapi import Response

from .. import agent_service
from ..agent_service import MAX_EMAIL_BYTES
from ..runtime import Runtime
from .core import ApiError
from .schemas import IngestIn


def decode_ingest(payload: IngestIn) -> tuple[bytes, str, bool]:
    """Turn an API payload into raw RFC822 bytes, a safe filename and the process flag."""
    if payload.content_base64 is not None:
        compact = "".join((payload.content_base64 or "").split())
        if not compact:
            raise ApiError(422, "empty_content", "Email content is empty.")
        if len(compact) > (MAX_EMAIL_BYTES * 4 // 3) + 16:
            raise ApiError(413, "email_too_large", "Email is too large to ingest.")
        try:
            raw = base64.b64decode(compact, validate=True)
        except (binascii.Error, ValueError):
            raise ApiError(422, "invalid_base64", "content_base64 is not valid base64.") from None
    else:
        raw = (payload.content or "").encode("utf-8")
    if not raw.strip():
        raise ApiError(422, "empty_content", "Email content is empty.")
    if len(raw) > MAX_EMAIL_BYTES:
        raise ApiError(413, "email_too_large",
                       f"Email is too large (limit {MAX_EMAIL_BYTES} bytes).")
    return raw, agent_service.safe_filename(payload.filename), bool(payload.process_now)


def ingest_response(runtime: Runtime, raw: bytes, filename: str, *,
                    process_now: bool = False) -> tuple[int, dict]:
    """Ingest one email and describe the stored row, queue job and immediate result."""
    by = agent_service.safe_filename(filename)
    try:
        created = agent_service.ingest_raw(runtime, raw, by, enqueue=True,
                                           process_now=process_now)
    except ValueError as e:
        raise ApiError(422, "invalid_email", str(e)) from None
    inbound_id = created["id"]
    row = agent_service.get_inbound(runtime, inbound_id)
    job = created.get("job")
    if job and job.get("id"):
        job = runtime.queue.get(job["id"]) or job
    res = created.get("result")
    result = None
    if res is not None:
        result = {"run_id": res.run_id, "outcome": res.outcome, "reason": res.reason}
    return (200 if created.get("duplicate") else 201), {
        "id": inbound_id,
        "duplicate": bool(created.get("duplicate")),
        "inbound": agent_service.serialize_inbound(row) if row is not None else None,
        "job": job,
        "result": result,
    }


def json_response(status_code: int, payload: dict) -> Response:
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=status_code, content=payload)
