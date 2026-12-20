"""Authentication routes: public config, login/logout and current session."""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from .. import __version__, auth
from ..runtime import (DEMO_ADMIN_EMAIL, DEMO_ADMIN_PASSWORD, Runtime)
from .core import (ApiError, Principal, capabilities, client_ip, get_optional_principal,
                   get_principal, get_rt)
from .schemas import LoginIn, SignupIn

router = APIRouter(prefix="/auth", tags=["auth"])

# Small per-process guard against password guessing. Serverless instances each keep
# their own window; edge rate limiting can be layered on top in deployment.
_WINDOW_SEC = 300
_MAX_FAILURES = 8
_failures: dict[str, list[float]] = {}

# Self-service sign-ups are throttled per IP (successful or not).
_MAX_SIGNUPS = 5
_signups: dict[str, list[float]] = {}


def _key(email: str, ip: str) -> str:
    return f"{(email or '').strip().lower()}|{ip}"


def _recent_failures(key: str, now: float) -> list[float]:
    cutoff = now - _WINDOW_SEC
    hits = [t for t in _failures.get(key, []) if t > cutoff]
    if hits:
        _failures[key] = hits
    else:
        _failures.pop(key, None)
    return hits


def _record_failure(key: str, now: float) -> None:
    hits = _recent_failures(key, now)
    hits.append(now)
    _failures[key] = hits[-(_MAX_FAILURES + 4):]


def _clear_failures(key: str) -> None:
    _failures.pop(key, None)


def _recent_signups(ip: str, now: float) -> list[float]:
    cutoff = now - _WINDOW_SEC
    hits = [t for t in _signups.get(ip, []) if t > cutoff]
    if hits:
        _signups[ip] = hits
    else:
        _signups.pop(ip, None)
    return hits


def _set_session_cookie(response: JSONResponse, token: str, rt: Runtime) -> None:
    response.set_cookie(
        key=auth.SESSION_COOKIE, value=token, max_age=rt.cfg.session_ttl_sec,
        httponly=True, secure=bool(rt.cfg.cookie_secure), samesite="lax", path="/",
    )


def _demo_credentials(rt: Runtime) -> dict | None:
    if not rt.demo_admin or rt.cfg.steward_env == "production":
        return None
    user = auth.get_user_by_email(rt.db, DEMO_ADMIN_EMAIL)
    if (user is None or not user.active or user.role != "admin"
            or not auth.verify_password(DEMO_ADMIN_PASSWORD, user.password_hash)):
        rt.demo_admin = False
        return None
    return {"email": DEMO_ADMIN_EMAIL, "password": DEMO_ADMIN_PASSWORD}


@router.get("/config")
def auth_config(rt: Runtime = Depends(get_rt)) -> dict:
    return {
        "app_name": "Steward",
        "version": __version__,
        "environment": rt.cfg.steward_env,
        "requires_login": True,
        "demo_credentials": _demo_credentials(rt),
        "signup_enabled": rt.cfg.signup_enabled,
        "signup_role": rt.cfg.signup_role if rt.cfg.signup_enabled else None,
    }


@router.post("/signup", status_code=201)
def signup(payload: SignupIn, request: Request, rt: Runtime = Depends(get_rt)) -> JSONResponse:
    if not rt.cfg.signup_enabled:
        raise ApiError(403, "signup_disabled", "Self-service sign-up is disabled.")
    ip = client_ip(request)
    now = time.monotonic()
    hits = _recent_signups(ip, now)
    if len(hits) >= _MAX_SIGNUPS:
        wait = max(1, int(_WINDOW_SEC - (now - hits[0])))
        raise ApiError(429, "too_many_attempts",
                       "Too many sign-up attempts. Try again shortly.",
                       headers={"Retry-After": str(wait)})
    _signups[ip] = hits + [now]
    try:
        user = auth.create_user(rt.db, payload.email, payload.password,
                                name=payload.name or "", role=rt.cfg.signup_role)
    except auth.UserExistsError:
        raise ApiError(409, "email_taken",
                       "An account with this email already exists.") from None
    except auth.UserRuleError as e:
        raise ApiError(422, "invalid_signup", str(e)) from None
    token = auth.create_session_token(user, rt.session_secret, rt.cfg.session_ttl_sec)
    rt.audit.append("auth", "auth", {"action": "signup", "email": user.email,
                                    "role": user.role, "ip": ip})
    response = JSONResponse({
        "user": auth.serialize_user(user),
        "capabilities": capabilities(user.role),
    }, status_code=201)
    _set_session_cookie(response, token, rt)
    return response


@router.post("/login")
def login(payload: LoginIn, request: Request, rt: Runtime = Depends(get_rt)) -> JSONResponse:
    email = payload.email.strip().lower()
    ip = client_ip(request)
    key = _key(email, ip)
    now = time.monotonic()
    hits = _recent_failures(key, now)
    if len(hits) >= _MAX_FAILURES:
        wait = max(1, int(_WINDOW_SEC - (now - hits[0])))
        raise ApiError(429, "too_many_attempts",
                       "Too many failed sign-in attempts. Try again shortly.",
                       headers={"Retry-After": str(wait)})
    user = auth.authenticate(rt.db, email, payload.password)
    if user is None:
        _record_failure(key, now)
        raise ApiError(401, "invalid_credentials", "Incorrect email or password.")
    _clear_failures(key)
    token = auth.create_session_token(user, rt.session_secret, rt.cfg.session_ttl_sec)
    rt.audit.append("auth", "auth", {"action": "login", "email": user.email, "ip": ip})
    response = JSONResponse({
        "user": auth.serialize_user(user),
        "capabilities": capabilities(user.role),
    })
    _set_session_cookie(response, token, rt)
    return response


@router.post("/logout")
def logout(request: Request, rt: Runtime = Depends(get_rt),
           who: Principal | None = Depends(get_optional_principal)) -> JSONResponse:
    if who is not None:
        rt.audit.append("auth", "auth", {"action": "logout", "email": who.email,
                                          "ip": client_ip(request)})
    response = JSONResponse({"ok": True})
    response.delete_cookie(auth.SESSION_COOKIE, path="/", samesite="lax",
                           secure=bool(rt.cfg.cookie_secure), httponly=True)
    return response


@router.get("/me")
def me(who: Principal = Depends(get_principal), rt: Runtime = Depends(get_rt)) -> dict:
    user = auth.get_user(rt.db, who.id)
    if user is None:
        raise ApiError(401, "unauthenticated", "Session is no longer valid.")
    return {
        "user": auth.serialize_user(user),
        "capabilities": capabilities(user.role),
    }
