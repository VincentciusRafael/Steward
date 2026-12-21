"""Authentication routes: public config, login/logout and current session."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from .. import __version__, auth, throttle
from ..runtime import (DEMO_ADMIN_EMAIL, DEMO_ADMIN_PASSWORD, Runtime)
from .core import (ApiError, Principal, capabilities, client_ip, get_optional_principal,
                   get_principal, get_rt)
from .schemas import LoginIn, SignupIn

router = APIRouter(prefix="/auth", tags=["auth"])

# Throttling is persisted in the database (throttle.py), so it is shared by every app
# instance and survives restarts. Edge rate limiting can still be layered on top.
_WINDOW_SEC = 300
_MAX_FAILURES = 8
_LOCK_SEC = 900              # a locked key stays locked for 15 minutes
# A second bucket per IP stops password spraying across many accounts from one host.
_MAX_IP_FAILURES = 20
_IP_LOCK_SEC = 900

# Self-service sign-ups are throttled per IP (successful or not).
_MAX_SIGNUPS = 5


def _key(email: str, ip: str) -> str:
    return f"{(email or '').strip().lower()}|{ip}"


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
    wait = throttle.retry_after(rt.db, "signup", ip, limit=_MAX_SIGNUPS, window_sec=_WINDOW_SEC)
    if wait is not None:
        raise ApiError(429, "too_many_attempts",
                       "Too many sign-up attempts. Try again shortly.",
                       headers={"Retry-After": str(wait)})
    throttle.record_failure(rt.db, "signup", ip, limit=_MAX_SIGNUPS,
                            window_sec=_WINDOW_SEC, lock_sec=_WINDOW_SEC)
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
    wait = throttle.retry_after(rt.db, "login", key, limit=_MAX_FAILURES, window_sec=_WINDOW_SEC)
    ip_wait = throttle.retry_after(rt.db, "login_ip", ip, limit=_MAX_IP_FAILURES,
                                   window_sec=_WINDOW_SEC)
    if wait is not None or ip_wait is not None:
        retry_after = max(w for w in (wait, ip_wait) if w is not None)
        raise ApiError(429, "too_many_attempts",
                       "Too many failed sign-in attempts. Try again shortly.",
                       headers={"Retry-After": str(retry_after)})
    user = auth.authenticate(rt.db, email, payload.password)
    if user is None:
        throttle.record_failure(rt.db, "login", key, limit=_MAX_FAILURES,
                                window_sec=_WINDOW_SEC, lock_sec=_LOCK_SEC)
        throttle.record_failure(rt.db, "login_ip", ip, limit=_MAX_IP_FAILURES,
                                window_sec=_WINDOW_SEC, lock_sec=_IP_LOCK_SEC)
        raise ApiError(401, "invalid_credentials", "Incorrect email or password.")
    throttle.clear(rt.db, "login", key)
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
