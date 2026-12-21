"""Internal endpoints for Vercel Cron, incoming mail hooks and queue dispatch."""
from __future__ import annotations

import hmac
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from .. import jobs
from ..agent_service import MAX_EMAIL_BYTES
from ..db.queue import JobNotDue
from ..integrations.ports import ProviderError
from ..integrations.sync import pull_mail
from ..run_recorder import DatabaseRunRecorder
from ..runtime import Runtime
from .core import ApiError, audit_control, get_rt
from .ingest import decode_ingest, ingest_response
from .schemas import IngestIn, QueueJobIn

log = logging.getLogger("steward.api.internal")
router = APIRouter(prefix="/internal", tags=["internal"])


def _supplied_secrets(request: Request) -> list[str]:
    values: list[str] = []
    auth = request.headers.get("authorization", "")
    if auth:
        parts = auth.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            values.append(parts[1].strip())
    for name in ("x-cron-secret", "x-steward-secret", "x-ingest-secret"):
        v = request.headers.get(name)
        if v:
            values.append(v.strip())
    return values


def _require_secret(request: Request, configured: list[str], label: str) -> None:
    secrets = [c for c in configured if c]
    if not secrets:
        raise ApiError(503, "not_configured", f"{label} secret is not configured on the server.")
    supplied = _supplied_secrets(request)
    ok = False
    for given in supplied:
        for expected in secrets:
            if hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8")):
                ok = True
    if not ok:
        raise ApiError(401, "unauthorized", "Invalid or missing secret.")


def _run_cron(request: Request, rt: Runtime) -> dict:
    _require_secret(request, [rt.cfg.cron_secret], "CRON_SECRET")
    # Pull new provider mail into the normal ingest pipeline first, then drain.
    mail_sync: dict
    try:
        mail_sync = pull_mail(rt)
    except ProviderError as exc:
        mail_sync = {"error": str(exc)}
    tick = jobs.tick(rt)
    failed_stale = DatabaseRunRecorder(rt.db).fail_stale_running()
    return {
        "ok": True,
        "mail_sync": mail_sync,
        "tick": tick,
        "queue": rt.queue.stats(),
        "stale_runs_failed": failed_stale,
        "time": datetime.now(timezone.utc).isoformat(),
    }


# GET (Vercel Cron) and POST (manual/queue callers) share one implementation but are
# registered separately so each gets a distinct OpenAPI operation id.
@router.get("/cron")
def cron_get(request: Request, rt: Runtime = Depends(get_rt)) -> dict:
    return _run_cron(request, rt)


@router.post("/cron")
def cron_post(request: Request, rt: Runtime = Depends(get_rt)) -> dict:
    return _run_cron(request, rt)


@router.post("/ingest")
async def internal_ingest(request: Request, filename: str = Query(default="message.eml", max_length=200),
                          process_now: bool = Query(default=False),
                          rt: Runtime = Depends(get_rt)) -> Response:
    _require_secret(request, [rt.cfg.ingest_secret], "STEWARD_INGEST_SECRET")
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > 2_900_000:
        raise ApiError(413, "email_too_large", "Email is too large to ingest.")
    body = await request.body()
    ctype = request.headers.get("content-type", "").lower()
    if "json" in ctype:
        import json
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(422, "invalid_json", "Request body is not valid JSON.") from None
        try:
            payload = IngestIn.model_validate(data)
        except ValidationError as e:
            raise ApiError(422, "validation_error", "Invalid request.",
                           details=[{"loc": ".".join(str(x) for x in err["loc"]),
                                     "msg": err["msg"], "type": err["type"]}
                                    for err in e.errors()][:20]) from None
        raw, name, now_flag = decode_ingest(payload)
        status_code, out = ingest_response(rt, raw, name, process_now=now_flag)
    else:
        raw = body
        if not raw.strip():
            raise ApiError(422, "empty_content", "Email content is empty.")
        if len(raw) > MAX_EMAIL_BYTES:
            raise ApiError(413, "email_too_large", "Email is too large to ingest.")
        status_code, out = ingest_response(rt, raw, filename, process_now=process_now)
    if not out.get("duplicate"):
        audit_control(rt, "internal_ingest", "ingest-endpoint", inbound_id=out["id"],
                      filename=out.get("inbound", {}).get("filename", filename)
                      if out.get("inbound") else filename)
    return JSONResponse(status_code=status_code, content=out)


@router.post("/queue")
def internal_queue(payload: QueueJobIn, request: Request,
                   rt: Runtime = Depends(get_rt)) -> Response:
    _require_secret(request, [rt.cfg.cron_secret, rt.cfg.ingest_secret], "Queue")
    job_id = payload.job_id.strip()
    if not job_id or rt.queue.get(job_id) is None:
        raise ApiError(404, "job_not_found", "Queue job not found.")
    try:
        result = jobs.run_job_by_id(rt, job_id)
    except JobNotDue as e:
        fresh = rt.queue.get(job_id)
        return JSONResponse(status_code=202, content={
            "ok": True, "deferred": True, "retry_after": e.retry_after,
            "job": fresh,
        })
    fresh = rt.queue.get(job_id)
    deferred = bool(result.get("deferred")) or result.get("status") == "pending"
    status_code = 202 if deferred else 200
    out = {"ok": True, "result": result, "job": fresh}
    if deferred:
        out["deferred"] = True
        out["retry_after"] = float(result.get("retry_after") or 30)
    return JSONResponse(status_code=status_code, content=out)
