"""FastAPI application factory: routing, security middleware, errors and SPA hosting."""
from __future__ import annotations

import logging
import mimetypes
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from .. import __version__
from ..config import Config
from ..db.engine import database_kind, schema_status
from ..runtime import Runtime
from .core import ApiError, get_rt
from . import (routes_auth, routes_calendar, routes_dashboard, routes_inbox,
               routes_integrations, routes_internal, routes_jobs, routes_reviews,
               routes_runs, routes_settings)

log = logging.getLogger("steward.api")

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob: https:; font-src 'self' data:; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}

PLACEHOLDER_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Steward Control Dashboard</title>
<style>body{font-family:system-ui,sans-serif;background:#0b1220;color:#e2e8f0;margin:0;
display:grid;place-items:center;min-height:100vh;padding:24px}main{max-width:560px}
code{background:#1e293b;padding:2px 6px;border-radius:6px}a{color:#7dd3fc}</style></head>
<body><main><h1>Steward Control Dashboard</h1>
<p>The API is running, but the frontend bundle was not found on this server.</p>
<p>Build the dashboard with <code>cd frontend &amp;&amp; npm install &amp;&amp; npm run build</code>,
or deploy the repository with the Vercel Services configuration. The REST API is available
at <a href="/api/health">/api/health</a>.</p></main></body></html>"""


def _harden(response, path: str):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    ctype = response.headers.get("content-type", "").lower()
    if ctype.startswith("text/html"):
        response.headers.setdefault("Content-Security-Policy", CSP)
    if path == "/api" or path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


def _error_response(status_code: int, code: str, message: str, path: str,
                    headers: dict[str, str] | None = None) -> JSONResponse:
    resp = JSONResponse(status_code=status_code,
                        content={"error": {"code": code, "message": message}},
                        headers=headers)
    return _harden(resp, path)


def _database_connected(rt: Runtime) -> bool:
    try:
        with rt.db.session() as s:
            s.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001 - reported as readiness, never leaked
        log.exception("health check: database is unavailable")
        return False


def _validation_details(exc: RequestValidationError) -> list[dict]:
    out = []
    for err in exc.errors()[:20]:
        loc = ".".join(str(p) for p in err.get("loc", []) if p not in ("body", "query", "path"))
        out.append({"loc": loc or "request", "msg": str(err.get("msg", "invalid")),
                    "type": str(err.get("type", "value_error"))})
    return out


def _resolve_dist(app) -> Path | None:
    explicit = getattr(app.state, "frontend_dist", None)
    if explicit:
        p = Path(explicit)
        return p if (p / "index.html").is_file() else None
    candidates: list[Path] = []
    rt = getattr(app.state, "runtime", None)
    if rt is not None and getattr(rt.cfg, "frontend_dist", ""):
        candidates.append(Path(rt.cfg.frontend_dist))
    env_dir = os.environ.get("STEWARD_FRONTEND_DIST", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    repo_root = Path(__file__).resolve().parents[4]
    candidates.append(repo_root / "frontend" / "dist")
    candidates.append(Path(__file__).resolve().parents[2] / "static")
    for cand in candidates:
        try:
            if (cand / "index.html").is_file():
                return cand.resolve()
        except OSError:
            continue
    return None


def create_app(runtime: Runtime | None = None, *, frontend_dist: str | Path | None = None) -> FastAPI:
    # Interactive docs and the OpenAPI schema are handy in development but are an
    # information-exposure surface in production, so they are only mounted outside it.
    environment = (runtime.cfg.steward_env if runtime is not None
                   else Config.load().steward_env)
    expose_docs = environment != "production"
    app = FastAPI(
        title="Steward Control Dashboard",
        version=__version__,
        docs_url="/api/docs" if expose_docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if expose_docs else None,
    )
    app.state.runtime = runtime
    app.state.frontend_dist = str(frontend_dist) if frontend_dist is not None else None

    # ------------------------------------------------------------------ errors
    @app.exception_handler(ApiError)
    async def _handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        resp = JSONResponse(status_code=exc.status_code, content=exc.body(), headers=exc.headers)
        return _harden(resp, request.url.path)

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        resp = JSONResponse(status_code=422, content={
            "error": {"code": "validation_error", "message": "Invalid request.",
                      "details": _validation_details(exc)},
        })
        return _harden(resp, request.url.path)

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else "http_error"
        message = exc.detail if isinstance(exc.detail, str) else "Request failed."
        if exc.status_code == 404 and request.url.path.startswith("/api/"):
            message = "API route not found."
        return _error_response(exc.status_code, code, message, request.url.path,
                               headers=dict(getattr(exc, "headers", None) or {}))

    @app.exception_handler(Exception)
    async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled API error on %s %s", request.method, request.url.path)
        return _error_response(500, "internal_error", "Internal server error.", request.url.path)

    # ---------------------------------------------------------------- security
    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        path = request.url.path
        if (request.method in MUTATING and path.startswith("/api/")
                and not path.startswith("/api/internal/")):
            if request.headers.get("x-steward-csrf") != "1":
                return _error_response(403, "csrf_required",
                                       "Missing X-Steward-CSRF header.", path)
            origin = request.headers.get("origin")
            if origin:
                origin_host = urlparse(origin).netloc.lower()
                allowed = set()
                host = request.headers.get("host", "").strip().lower()
                if host:
                    allowed.add(host)
                xfh = request.headers.get("x-forwarded-host", "").split(",", 1)[0].strip().lower()
                if xfh:
                    allowed.add(xfh)
                if not origin_host or origin_host not in allowed:
                    return _error_response(403, "csrf_origin_mismatch",
                                           "Cross-origin request rejected.", path)
            site = request.headers.get("sec-fetch-site", "").strip().lower()
            if site == "cross-site":
                return _error_response(403, "csrf_cross_site",
                                       "Cross-site request rejected.", path)
        response = await call_next(request)
        return _harden(response, path)

    # ------------------------------------------------------------------- api
    @app.get("/api/health", tags=["health"])
    def health(rt: Runtime = Depends(get_rt)) -> JSONResponse:
        """Liveness + database readiness summary. Always 200 while the app answers."""
        connected = _database_connected(rt)
        schema = (schema_status(rt.db) if connected else
                  {"current": False, "missing_tables": None, "missing_columns": None})
        ready = connected and bool(schema["current"])
        return JSONResponse({
            "ok": ready, "status": "ok" if ready else "degraded",
            "app": "steward", "backend": "available", "version": __version__,
            "database": database_kind(rt.db), "database_connected": connected,
            "schema": schema, "environment": rt.cfg.steward_env,
            "time": datetime.now(timezone.utc).isoformat(),
        })

    @app.get("/api/health/ready", tags=["health"])
    def readiness(rt: Runtime = Depends(get_rt)) -> JSONResponse:
        """Readiness probe: 200 only when the database is reachable and in sync."""
        connected = _database_connected(rt)
        schema = (schema_status(rt.db) if connected else
                  {"current": False, "missing_tables": None, "missing_columns": None})
        ready = connected and bool(schema["current"])
        return JSONResponse({
            "ok": ready, "status": "ready" if ready else "not_ready",
            "database_connected": connected, "schema": schema,
            "time": datetime.now(timezone.utc).isoformat(),
        }, status_code=200 if ready else 503)

    for router in (
        routes_auth.router, routes_dashboard.router, routes_runs.router,
        routes_inbox.router, routes_reviews.router, routes_calendar.router,
        routes_settings.router, routes_integrations.router, routes_jobs.router,
        routes_internal.router,
    ):
        app.include_router(router, prefix="/api")

    # ------------------------------------------------------------------- spa
    @app.get("/", include_in_schema=False)
    def root(request: Request):
        return _serve_spa(request.app, "")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str, request: Request):
        if full_path == "api" or full_path.startswith("api/"):
            raise ApiError(404, "not_found", "API route not found.")
        return _serve_spa(request.app, full_path)

    return app


def _serve_spa(app: Any, full_path: str):
    dist = _resolve_dist(app)
    if dist is None:
        return HTMLResponse(PLACEHOLDER_HTML, status_code=200)
    rel = full_path.strip("/")
    dist_root = dist.resolve()
    if rel:
        candidate = (dist / rel).resolve()
        try:
            inside = candidate.is_relative_to(dist_root)
        except ValueError:
            inside = False
        if inside and candidate.is_file():
            media = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
            cache = "public, max-age=31536000, immutable" if rel.startswith("assets/") else "no-cache"
            return FileResponse(candidate, media_type=media, headers={"Cache-Control": cache})
        if Path(rel).suffix:
            raise ApiError(404, "not_found", "File not found.")
    index = dist / "index.html"
    return FileResponse(index, media_type="text/html", headers={"Cache-Control": "no-cache"})
