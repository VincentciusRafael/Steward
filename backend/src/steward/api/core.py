"""API error types, shared dependencies and small helpers."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, TypeVar

from fastapi import Depends, Request

from ..auth import (ROLE_RANK, SESSION_COOKIE, password_version, verify_session_token)
from ..db.models import User, ensure_utc
from ..runtime import Runtime, get_runtime

T = TypeVar("T")


class ApiError(Exception):
    """An expected API failure with a stable machine-readable code."""

    def __init__(self, status_code: int, code: str, message: str, *,
                 details: Any = None, headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.code = str(code)
        self.message = str(message)
        self.details = details
        self.headers = headers or {}

    def body(self) -> dict:
        err: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details is not None:
            err["details"] = self.details
        return {"error": err}


@dataclass(frozen=True)
class Principal:
    id: str
    email: str
    name: str
    role: str
    active: bool = True

    @property
    def actor(self) -> str:
        return self.email[:200]


def get_rt(request: Request) -> Runtime:
    """The Runtime attached to the app, or the process-wide lazy one."""
    rt = getattr(request.app.state, "runtime", None)
    if rt is None:
        rt = get_runtime()
        request.app.state.runtime = rt
    return rt


def principal_from_request(request: Request, rt: Runtime) -> Principal | None:
    token = request.cookies.get(SESSION_COOKIE)
    payload = verify_session_token(token, rt.session_secret)
    if not payload:
        return None
    user: User | None = None
    with rt.db.session() as s:
        user = s.get(User, str(payload.get("sub") or ""))
    if user is None or not user.active:
        return None
    # Password changes revoke every session issued before the change.
    if payload.get("pv") != password_version(user):
        return None
    return Principal(id=user.id, email=user.email, name=user.name or user.email.split("@", 1)[0],
                     role=user.role, active=bool(user.active))


def get_principal(request: Request, rt: Runtime = Depends(get_rt)) -> Principal:
    who = principal_from_request(request, rt)
    if who is None:
        raise ApiError(401, "unauthenticated", "Authentication required. Please sign in.")
    return who


def get_optional_principal(request: Request, rt: Runtime = Depends(get_rt)) -> Principal | None:
    return principal_from_request(request, rt)


def capabilities(role: str) -> dict[str, bool]:
    rank = ROLE_RANK.get(role, 0)
    return {
        "read": rank >= 1,
        "control": rank >= 2,      # agent start/stop/resume/kill, queue tick
        "review": rank >= 2,       # approve/reject held mail
        "inbox": rank >= 2,        # ingest and retry inbox messages
        "calendar": rank >= 2,     # create/edit/delete calendar events
        "integrations": rank >= 2,  # connect/disconnect mail and calendar providers
        "settings": rank >= 3,     # change operational settings
        "users": rank >= 3,        # manage dashboard accounts
    }


def require_min_role(minimum: str) -> Callable[..., Principal]:
    need = ROLE_RANK[minimum]

    def dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if ROLE_RANK.get(principal.role, 0) < need:
            raise ApiError(403, "forbidden",
                           f"This action requires the {minimum} role (you are {principal.role}).")
        return principal

    return dependency


require_principal = get_principal
require_operator = require_min_role("operator")
require_admin = require_min_role("admin")


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",", 1)[0].strip()[:80] or "unknown"
    if request.client is not None:
        return (request.client.host or "unknown")[:80]
    return "unknown"


def iso(dt: datetime | None) -> str | None:
    dt = ensure_utc(dt)
    return dt.isoformat() if dt else None


def audit_control(rt: Runtime, action: str, actor: str, **data) -> dict:
    """Append a dashboard/operator action to the hash-chained audit log."""
    payload = {"action": action, "by": actor[:200], **data}
    return rt.audit.append("control", "control", payload)


def to_utc(value: datetime, *, field: str = "time", require_tz: bool = True) -> datetime:
    if value.tzinfo is None:
        if require_tz:
            raise ApiError(422, "invalid_datetime", f"{field} must include a timezone offset.")
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
