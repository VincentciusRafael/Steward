"""OAuth connection management and mail synchronization for external providers.

Secrets and token values are never returned: the status payload reports only
provider names, connected accounts, scopes, status and booleans.
"""
from __future__ import annotations

import logging
import urllib.parse

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse

from ..config import Config
from ..integrations import oauth, oauth_store
from ..integrations.crypto import decrypt_token
from ..integrations.factory import build_integrations
from ..integrations.ports import ProviderError
from ..integrations.sync import pull_mail
from ..runtime import Runtime
from .core import (ApiError, Principal, audit_control, get_optional_principal,
                   get_rt, require_operator, require_principal)

log = logging.getLogger("steward.api.integrations")
router = APIRouter(tags=["integrations"])

_PROVIDERS = (oauth.GOOGLE, oauth.MICROSOFT)


def _redirect_uri(request: Request, cfg: Config) -> str:
    if cfg.oauth_redirect_uri:
        return cfg.oauth_redirect_uri
    base = (cfg.public_url or str(request.base_url)).rstrip("/")
    return f"{base}/api/integrations/oauth/callback"


def _status(rt: Runtime, request: Request) -> dict:
    credentials = oauth_store.list_credentials(rt.db)
    try:
        summary = build_integrations(
            rt.cfg, rt.db, key_material=rt.token_key_material()).summary()
    except ProviderError as exc:
        summary = {"mail": rt.cfg.mail_provider, "calendar": rt.cfg.calendar_provider,
                   "available": {}, "connected": {}, "error": str(exc)}
    providers = []
    for name in _PROVIDERS:
        creds = oauth.provider_credentials(rt.cfg, name)
        accounts = [oauth_store.serialize_credential(row) for row in credentials
                    if row.provider == name]
        providers.append({
            "provider": name,
            "label": "Google (Gmail + Calendar)" if name == oauth.GOOGLE
            else "Microsoft (Outlook + Calendar)",
            "configured": creds.configured,
            "accounts": accounts,
            "connected": any(a.get("status") == "connected" for a in accounts),
        })
    return {
        "providers": providers,
        "mail_provider": summary.get("mail"),
        "calendar_provider": summary.get("calendar"),
        "active": {"mail": summary.get("mail"), "calendar": summary.get("calendar")},
        "connected": summary.get("connected", {}),
        "available": summary.get("available", {}),
        "error": summary.get("error", ""),
        "redirect_uri": _redirect_uri(request, rt.cfg),
        "token_storage": "encrypted" if rt.token_key_material() else "unconfigured",
    }


def _safe_next(value: str | None) -> str:
    path = (value or "/settings").strip()
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/settings"
    return path[:300]


def _redirect_result(path: str, *, integration: str, provider: str = "",
                     reason: str = "") -> RedirectResponse:
    query = {"integration": integration}
    if provider:
        query["provider"] = provider
    if reason:
        query["reason"] = reason
    sep = "&" if "?" in path else "?"
    return RedirectResponse(f"{path}{sep}{urllib.parse.urlencode(query)}", status_code=302)


@router.get("/integrations")
def get_integrations(request: Request, who: Principal = Depends(require_principal),
                     rt: Runtime = Depends(get_rt)) -> dict:
    return _status(rt, request)


@router.post("/integrations/{provider}/connect")
def connect_integration(provider: str, request: Request, next: str = Query(default="/settings"),
                        who: Principal = Depends(require_operator),
                        rt: Runtime = Depends(get_rt)) -> dict:
    try:
        provider = oauth.normalize_provider(provider)
        creds = oauth.provider_credentials(rt.cfg, provider)
        if not creds.configured:
            raise ProviderError(
                f"{provider} OAuth is not configured on the server: set "
                f"{provider.upper()}_CLIENT_ID and {provider.upper()}_CLIENT_SECRET")
        if not rt.token_key_material():
            raise ProviderError("OAuth token storage is not configured "
                                "(set SESSION_SECRET or STEWARD_TOKEN_ENCRYPTION_KEY)")
        state = oauth.make_state(rt.session_secret, provider, next_path=_safe_next(next))
        url = oauth.authorization_url(rt.cfg, provider, _redirect_uri(request, rt.cfg), state)
    except ProviderError as exc:
        raise ApiError(409, "integration_not_configured", str(exc)) from None
    audit_control(rt, "integration_connect_start", who.actor, provider=provider)
    return {"provider": provider, "authorization_url": url}


@router.get("/integrations/oauth/callback")
def oauth_callback(request: Request, code: str = Query(default=""),
                   state: str = Query(default=""), error: str = Query(default=""),
                   who: Principal | None = Depends(get_optional_principal),
                   rt: Runtime = Depends(get_rt)):
    if who is None:
        return RedirectResponse("/login?next=/settings", status_code=302)
    try:
        parsed = oauth.parse_state(rt.session_secret, state)
    except ProviderError as exc:
        raise ApiError(400, "invalid_oauth_state", str(exc)) from None
    provider, next_path = parsed["provider"], parsed["next"]
    if error:
        audit_control(rt, "integration_connect_failed", who.actor, provider=provider,
                      reason=str(error)[:100])
        return _redirect_result(next_path, integration="error", provider=provider,
                                reason="denied")
    if not code.strip():
        raise ApiError(400, "missing_code", "The OAuth callback did not include a code.")
    try:
        tokens = oauth.exchange_code(rt.cfg, provider, code, _redirect_uri(request, rt.cfg))
        email = oauth.fetch_account_email(provider, tokens["access_token"])
        row = oauth_store.save_credential(
            rt.db, rt.token_key_material(), provider=provider, account_email=email,
            tokens=tokens, actor=who.actor, scopes=str(tokens.get("scope") or ""))
    except ProviderError as exc:
        log.warning("OAuth callback for %s failed: %s", provider, exc)
        audit_control(rt, "integration_connect_failed", who.actor, provider=provider)
        return _redirect_result(next_path, integration="error", provider=provider,
                                reason="provider_error")
    audit_control(rt, "integration_connected", who.actor, provider=provider,
                  account_email=row.account_email)
    return _redirect_result(next_path, integration="connected", provider=provider)


@router.post("/integrations/{provider}/disconnect")
def disconnect_integration(provider: str, who: Principal = Depends(require_operator),
                           rt: Runtime = Depends(get_rt)) -> dict:
    try:
        provider = oauth.normalize_provider(provider)
    except ProviderError as exc:
        raise ApiError(422, "unknown_provider", str(exc)) from None
    rows = [row for row in oauth_store.list_credentials(rt.db) if row.provider == provider]
    if not rows:
        raise ApiError(404, "not_connected", f"{provider} is not connected.")
    revoked = False
    for row in rows:
        try:
            token = decrypt_token(row.encrypted_access_token, rt.token_key_material())
            revoked = oauth.revoke_token(rt.cfg, provider, token) or revoked
        except Exception:  # noqa: BLE001 - local disconnect must still succeed
            pass
    deleted = oauth_store.delete_credential(rt.db, provider)
    audit_control(rt, "integration_disconnected", who.actor, provider=provider,
                  accounts=len(rows), provider_revoked=revoked)
    return {"provider": provider, "disconnected": deleted, "provider_revoked": revoked}


@router.post("/integrations/mail/sync")
def sync_mail(who: Principal = Depends(require_operator),
              rt: Runtime = Depends(get_rt)) -> dict:
    try:
        result = pull_mail(rt)
    except ProviderError as exc:
        raise ApiError(502, "mail_sync_failed", str(exc)) from None
    audit_control(rt, "mail_sync", who.actor, provider=result.get("provider"),
                  fetched=result.get("fetched"), ingested=result.get("ingested"),
                  duplicates=result.get("duplicates"))
    return result


__all__ = ["router"]
