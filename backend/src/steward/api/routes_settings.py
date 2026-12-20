"""Settings and user management endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from .. import auth
from ..auth import (UserExistsError, UserNotFoundError, UserRuleError, create_user,
                    list_users, update_user)
from ..db.models import User
from ..db.engine import database_kind
from ..runtime import Runtime
from ..settings_service import (defaults, get_settings, stored_settings, update_settings)
from .core import ApiError, Principal, audit_control, get_rt, require_admin, require_principal
from .schemas import SettingsIn, UserCreateIn, UserUpdateIn

router = APIRouter(tags=["settings"])
require_viewer = require_principal


def _settings_payload(rt: Runtime) -> dict:
    cfg = rt.cfg
    db = rt.db
    values = get_settings(db, cfg)
    provider = values.get("llm_provider", cfg.llm_provider)
    llm_available = provider == "mock" or bool(cfg.anthropic_api_key)
    return {
        "settings": values,
        "overrides": stored_settings(db),
        "defaults": defaults(cfg),
        "environment": {
            "environment": cfg.steward_env,
            "database": database_kind(db),
            "llm_provider": provider,
            "llm_model": values.get("llm_model", cfg.llm_model),
            "llm_configured": bool(llm_available),
            "queue_mode": cfg.queue_mode,
            "inline_jobs": bool(rt.inline_processing),
            "workflows_enabled": bool(cfg.workflows_enabled),
            "blob_enabled": bool(cfg.blob_enabled),
            "cookie_secure": bool(cfg.cookie_secure),
            "demo_seed_enabled": bool(cfg.demo_seed),
            "session_ttl_sec": int(cfg.session_ttl_sec),
            "cron_configured": bool(cfg.cron_secret),
            "ingest_configured": bool(cfg.ingest_secret),
            "admin_bootstrap_configured": bool(cfg.admin_email and cfg.admin_password),
            "signup_mode": cfg.signup_mode,
            "signup_role": cfg.signup_role,
        },
    }


@router.get("/settings")
def get_settings_route(who: Principal = Depends(require_viewer),
                       rt: Runtime = Depends(get_rt)) -> dict:
    return _settings_payload(rt)


@router.put("/settings")
def put_settings(payload: SettingsIn, who: Principal = Depends(require_admin),
                 rt: Runtime = Depends(get_rt)) -> dict:
    if not payload.settings:
        raise ApiError(422, "empty_settings", "Provide at least one setting to update.")
    try:
        update_settings(rt.db, payload.settings, actor=who.actor)
    except (ValueError, TypeError) as e:
        raise ApiError(422, "invalid_setting", str(e)) from None
    audit_control(rt, "settings_update", who.actor, keys=sorted(payload.settings.keys()))
    return _settings_payload(rt)


# ---------------------------------------------------------------------------
# Users (admin only)
# ---------------------------------------------------------------------------
@router.get("/users")
def get_users(who: Principal = Depends(require_admin),
              rt: Runtime = Depends(get_rt)) -> dict:
    users = [auth.serialize_user(u) for u in list_users(rt.db)]
    return {"items": users, "total": len(users)}


@router.post("/users", status_code=201)
def post_user(payload: UserCreateIn, who: Principal = Depends(require_admin),
              rt: Runtime = Depends(get_rt)) -> dict:
    try:
        user = create_user(rt.db, payload.email, payload.password,
                           name=payload.name or "", role=payload.role)
    except UserExistsError as e:
        raise ApiError(409, "user_exists", str(e)) from None
    except (UserRuleError, ValueError) as e:
        raise ApiError(422, "invalid_user", str(e)) from None
    out = auth.serialize_user(user)
    audit_control(rt, "user_create", who.actor, user_id=user.id, email=user.email,
                  role=user.role)
    return out


@router.patch("/users/{user_id}")
def patch_user(user_id: str, payload: UserUpdateIn, who: Principal = Depends(require_admin),
               rt: Runtime = Depends(get_rt)) -> dict:
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise ApiError(422, "empty_update", "No fields were provided to update.")
    if user_id == who.id and changes.get("active") is False:
        raise ApiError(409, "cannot_deactivate_self", "You cannot deactivate your own account.")
    if changes.get("role") is None and "role" in changes:
        raise ApiError(422, "invalid_role", "role cannot be null.")
    if changes.get("active") is None and "active" in changes:
        raise ApiError(422, "invalid_active", "active must be true or false.")
    if changes.get("password") is None:
        changes.pop("password", None)
    try:
        user = update_user(rt.db, user_id, changes)
    except UserNotFoundError as e:
        raise ApiError(404, "user_not_found", str(e)) from None
    except (UserRuleError, ValueError) as e:
        raise ApiError(422, "invalid_user", str(e)) from None
    out = auth.serialize_user(user)
    revoked = bool("password" in changes and user_id == who.id)
    audit_control(rt, "user_update", who.actor, user_id=user.id, email=user.email,
                  fields=sorted(changes.keys()), role=user.role, active=bool(user.active))
    return {"user": out, "sessions_revoked": revoked}


@router.delete("/users/{user_id}")
def delete_user(user_id: str, who: Principal = Depends(require_admin),
                rt: Runtime = Depends(get_rt)) -> dict:
    if user_id == who.id:
        raise ApiError(409, "cannot_delete_self", "You cannot delete your own account.")
    with rt.db.write_lock, rt.db.session() as s:
        target = s.get(User, user_id)
        if target is None:
            raise ApiError(404, "user_not_found", "User not found.")
        if target.role == "admin" and target.active:
            others = int(s.scalar(
                select(func.count()).select_from(User).where(
                    User.id != target.id, User.role == "admin", User.active.is_(True))
            ) or 0)
            if others == 0:
                raise ApiError(409, "last_admin", "Cannot delete the last active admin.")
        email, role = target.email, target.role
        s.delete(target)
    audit_control(rt, "user_delete", who.actor, user_id=user_id, email=email, role=role)
    return {"deleted": True, "id": user_id}
