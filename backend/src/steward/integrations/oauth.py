"""OAuth 2.0 for Gmail/Google Calendar and Microsoft Graph.

Only the token endpoints are called here; provider API calls live in the
adapters. Client secrets are read from the server environment and never
returned to the browser.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import urllib.parse
from dataclasses import dataclass

from ..config import Config
from . import http
from .ports import ProviderError

GOOGLE = "google"
MICROSOFT = "microsoft"
PROVIDERS = (GOOGLE, MICROSOFT)

# Provider names accepted from configuration and the API.
ALIASES = {
    "google": GOOGLE, "gmail": GOOGLE, "google_calendar": GOOGLE, "google-calendar": GOOGLE,
    "microsoft": MICROSOFT, "graph": MICROSOFT, "outlook": MICROSOFT,
    "microsoft_graph": MICROSOFT, "microsoft-graph": MICROSOFT,
}

SCOPES = {
    GOOGLE: (
        "openid", "email",
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/calendar",
    ),
    MICROSOFT: (
        "offline_access", "openid", "email",
        "https://graph.microsoft.com/User.Read",
        "https://graph.microsoft.com/Mail.ReadWrite",
        "https://graph.microsoft.com/Mail.Send",
        "https://graph.microsoft.com/Calendars.ReadWrite",
    ),
}

_AUTHORIZE = {
    GOOGLE: "https://accounts.google.com/o/oauth2/v2/auth",
    MICROSOFT: "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize",
}
_TOKEN = {
    GOOGLE: "https://oauth2.googleapis.com/token",
    MICROSOFT: "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
}
_REVOKE = {
    GOOGLE: "https://oauth2.googleapis.com/revoke",
}


@dataclass(frozen=True)
class ProviderCredentials:
    provider: str
    client_id: str
    client_secret: str
    tenant: str = "common"

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret)


def normalize_provider(name: str | None) -> str:
    key = (name or "").strip().lower()
    provider = ALIASES.get(key)
    if provider is None:
        raise ProviderError(f"unknown OAuth provider {name!r} (supported: google, microsoft)")
    return provider


def provider_credentials(cfg: Config, provider: str) -> ProviderCredentials:
    provider = normalize_provider(provider)
    if provider == GOOGLE:
        return ProviderCredentials(provider, cfg.google_client_id, cfg.google_client_secret)
    tenant = (cfg.microsoft_tenant or "common").strip() or "common"
    return ProviderCredentials(provider, cfg.microsoft_client_id,
                               cfg.microsoft_client_secret, tenant)


def _tenant(cfg: Config) -> str:
    return urllib.parse.quote((cfg.microsoft_tenant or "common").strip() or "common", safe="")


def authorization_url(cfg: Config, provider: str, redirect_uri: str, state: str) -> str:
    """Build the provider consent URL. Includes offline access for refresh tokens."""
    creds = provider_credentials(cfg, provider)
    if not creds.configured:
        raise ProviderError(
            f"{creds.provider} OAuth is not configured on the server "
            f"(set {creds.provider.upper()}_CLIENT_ID and _CLIENT_SECRET)")
    if not redirect_uri.startswith(("http://", "https://")):
        raise ProviderError("the OAuth redirect URI must be an absolute http(s) URL")
    params = {
        "client_id": creds.client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES[creds.provider]),
        "state": state,
        "access_type": "offline",          # Google: issue a refresh token
        "prompt": "consent",               # Google: re-issue a refresh token when reconnecting
        "include_granted_scopes": "true",
    }
    if creds.provider == MICROSOFT:
        params.pop("access_type", None)
        params.pop("prompt", None)
        params.pop("include_granted_scopes", None)
        params["prompt"] = "select_account"
    base = _AUTHORIZE[creds.provider]
    if creds.provider == MICROSOFT:
        base = base.format(tenant=_tenant(cfg))
    return f"{base}?{urllib.parse.urlencode(params)}"


def exchange_code(cfg: Config, provider: str, code: str, redirect_uri: str) -> dict:
    """Exchange an authorization code for tokens."""
    creds = provider_credentials(cfg, provider)
    if not creds.configured:
        raise ProviderError(f"{creds.provider} OAuth is not configured on the server")
    if not (code or "").strip():
        raise ProviderError("the OAuth callback did not include a code")
    url = _TOKEN[creds.provider].format(tenant=_tenant(cfg))
    data = {
        "grant_type": "authorization_code",
        "code": code.strip(),
        "redirect_uri": redirect_uri,
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
    }
    if creds.provider == MICROSOFT:
        data["scope"] = " ".join(SCOPES[MICROSOFT])
    payload = http.request_json("POST", url, data=data, expect=(200,))
    return _check_token_payload(payload)


def refresh_access_token(cfg: Config, provider: str, refresh_token: str) -> dict:
    """Use a stored refresh token to obtain a new access token."""
    creds = provider_credentials(cfg, provider)
    if not creds.configured:
        raise ProviderError(f"{creds.provider} OAuth is not configured on the server")
    if not refresh_token:
        raise ProviderError("no refresh token is stored; reconnect the integration")
    url = _TOKEN[creds.provider].format(tenant=_tenant(cfg))
    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
    }
    if creds.provider == MICROSOFT:
        data["scope"] = " ".join(SCOPES[MICROSOFT])
    try:
        payload = http.request_json("POST", url, data=data, expect=(200,))
    except ProviderError as exc:
        raise ProviderError(
            f"{creds.provider} token refresh failed (permission may be revoked): {exc}") from None
    out = _check_token_payload(payload)
    # Providers usually keep the old refresh token; keep it when omitted.
    out.setdefault("refresh_token", refresh_token)
    return out


def revoke_token(cfg: Config, provider: str, token: str) -> bool:
    """Best-effort revoke at the provider. Local deletion happens regardless."""
    if not token:
        return False
    try:
        provider = normalize_provider(provider)
    except ProviderError:
        return False
    url = _REVOKE.get(provider)
    if not url:
        return False
    try:
        http.request("POST", url, data={"token": token}, expect=(200, 204))
        return True
    except ProviderError:
        return False


def _check_token_payload(payload: dict) -> dict:
    token = str(payload.get("access_token") or "").strip()
    if not token:
        raise ProviderError("the OAuth provider did not return an access token")
    out = dict(payload)
    out["access_token"] = token
    try:
        out["expires_in"] = int(payload.get("expires_in") or 0)
    except (TypeError, ValueError):
        out["expires_in"] = 0
    return out


def fetch_account_email(provider: str, access_token: str) -> str:
    """Identify the connected mailbox (never used for authorization decisions)."""
    provider = normalize_provider(provider)
    headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
    if provider == GOOGLE:
        data = http.request_json(
            "GET", "https://gmail.googleapis.com/gmail/v1/users/me/profile", headers=headers)
        email = data.get("emailAddress") or ""
    else:
        data = http.request_json(
            "GET", "https://graph.microsoft.com/v1.0/me?$select=mail,userPrincipalName",
            headers=headers)
        email = data.get("mail") or data.get("userPrincipalName") or ""
    return str(email).strip().lower()


# ---------------------------------------------------------------------------
# Signed OAuth state (CSRF protection for the callback)
# ---------------------------------------------------------------------------
def make_state(secret: str, provider: str, *, next_path: str = "/settings",
               ttl: int = 600, now: float | None = None) -> str:
    if not secret:
        raise ProviderError("a session secret is required to start OAuth")
    path = _safe_next(next_path)
    payload = {
        "p": normalize_provider(provider),
        "n": path,
        "e": int(now if now is not None else time.time()) + max(60, int(ttl)),
        "r": secrets.token_hex(8),
    }
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    return f"{body}.{_sign(secret, body)}"


def parse_state(secret: str, state: str, *, now: float | None = None) -> dict:
    """Validate signature and expiry, and return {"provider", "next"}."""
    if not secret:
        raise ProviderError("a session secret is required to complete OAuth")
    body, _, signature = (state or "").partition(".")
    if not body or not signature:
        raise ProviderError("the OAuth state is missing or invalid")
    if not hmac.compare_digest(signature, _sign(secret, body)):
        raise ProviderError("the OAuth state signature is invalid")
    try:
        payload = json.loads(_unb64(body).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ProviderError("the OAuth state is malformed") from None
    if not isinstance(payload, dict):
        raise ProviderError("the OAuth state is malformed")
    expires = int(payload.get("e") or 0)
    if expires < int(now if now is not None else time.time()):
        raise ProviderError("the OAuth state expired; try connecting again")
    return {"provider": normalize_provider(payload.get("p")),
            "next": _safe_next(payload.get("n") or "/settings")}


def _safe_next(path: str) -> str:
    value = str(path or "/settings").strip()
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/settings"
    return value[:300]


def _sign(secret: str, body: str) -> str:
    return hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).hexdigest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(value: str) -> bytes:
    padded = value + "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


__all__ = [
    "GOOGLE", "MICROSOFT", "PROVIDERS", "SCOPES", "ProviderCredentials",
    "normalize_provider", "provider_credentials", "authorization_url", "exchange_code",
    "refresh_access_token", "revoke_token", "fetch_account_email",
    "make_state", "parse_state",
]
