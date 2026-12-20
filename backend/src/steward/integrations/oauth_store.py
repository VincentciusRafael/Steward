"""Persistence and lifecycle of OAuth credentials.

Tokens are encrypted before they reach the database and decrypted only in the
process that calls a provider. Public serialization never includes a token.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from ..config import Config
from ..db.engine import Database
from ..db.models import OAuthCredential, ensure_utc, utcnow
from . import oauth
from .crypto import decrypt_token, encrypt_token
from .ports import ProviderError

_REFRESH_SKEW = timedelta(seconds=90)


def _now(value: datetime | None = None) -> datetime:
    return ensure_utc(value) or datetime.now(timezone.utc)


def key_material(cfg: Config, session_secret: str = "") -> str:
    """The encryption key: explicit token key first, then the session secret."""
    return (cfg.token_encryption_key or session_secret or cfg.session_secret or "").strip()


def save_credential(db: Database, material: str, *, provider: str, account_email: str,
                    tokens: dict, actor: str = "", scopes: str = "",
                    now: datetime | None = None) -> OAuthCredential:
    """Insert or update a connection. Raises if the token payload is unusable."""
    provider = oauth.normalize_provider(provider)
    access = str(tokens.get("access_token") or "").strip()
    if not access:
        raise ProviderError("the OAuth provider did not return an access token")
    refresh = str(tokens.get("refresh_token") or "").strip()
    account = (account_email or "").strip().lower()[:300]
    stamp = _now(now)
    try:
        expires_in = int(tokens.get("expires_in") or 0)
    except (TypeError, ValueError):
        expires_in = 0
    expires_at = stamp + timedelta(seconds=expires_in) if expires_in > 0 else None
    scope_text = str(scopes or tokens.get("scope") or "")[:1000]
    with db.write_lock, db.session() as s:
        row = s.scalars(select(OAuthCredential).where(
            OAuthCredential.provider == provider,
            OAuthCredential.account_email == account)).first()
        if row is None:
            row = OAuthCredential(
                id=uuid.uuid4().hex[:16], provider=provider, account_email=account,
                encrypted_access_token="", encrypted_refresh_token="",
                scopes="", status="connected", last_error="", connected_by=actor[:200],
                created_at=stamp, updated_at=stamp)
            s.add(row)
        row.encrypted_access_token = encrypt_token(access, material)
        if refresh:
            row.encrypted_refresh_token = encrypt_token(refresh, material)
        row.expires_at = expires_at
        row.scopes = scope_text
        row.status = "connected"
        row.last_error = ""
        row.updated_at = stamp
        s.flush()
        s.expunge(row)
    return row


def get_credential(db: Database, provider: str, account_email: str | None = None,
                   *, connected_only: bool = False) -> OAuthCredential | None:
    provider = oauth.normalize_provider(provider)
    with db.session() as s:
        stmt = select(OAuthCredential).where(OAuthCredential.provider == provider)
        if account_email:
            stmt = stmt.where(OAuthCredential.account_email == account_email.strip().lower())
        if connected_only:
            stmt = stmt.where(OAuthCredential.status == "connected")
        return s.scalars(stmt.order_by(OAuthCredential.updated_at.desc())).first()


def list_credentials(db: Database) -> list[OAuthCredential]:
    with db.session() as s:
        return list(s.scalars(
            select(OAuthCredential).order_by(OAuthCredential.provider,
                                            OAuthCredential.account_email)).all())


def delete_credential(db: Database, provider: str, account_email: str | None = None) -> int:
    provider = oauth.normalize_provider(provider)
    with db.write_lock, db.session() as s:
        stmt = select(OAuthCredential).where(OAuthCredential.provider == provider)
        if account_email:
            stmt = stmt.where(OAuthCredential.account_email == account_email.strip().lower())
        rows = list(s.scalars(stmt).all())
        for row in rows:
            s.delete(row)
        return len(rows)


def mark_status(db: Database, provider: str, account_email: str, status: str,
                error: str = "") -> None:
    try:
        provider = oauth.normalize_provider(provider)
    except ProviderError:
        return
    with db.write_lock, db.session() as s:
        row = s.scalars(select(OAuthCredential).where(
            OAuthCredential.provider == provider,
            OAuthCredential.account_email == (account_email or "").strip().lower())).first()
        if row is not None:
            row.status = status[:20]
            row.last_error = " ".join((error or "").split())[:500]
            row.updated_at = utcnow()


def access_token(db: Database, cfg: Config, material: str, provider: str,
                 account_email: str | None = None, *, now: datetime | None = None) -> str:
    """Return a valid access token, refreshing and persisting it when needed."""
    provider = oauth.normalize_provider(provider)
    row = get_credential(db, provider, account_email)
    if row is None:
        raise ProviderError(f"{provider} is not connected. Connect it from Settings.")
    if row.status != "connected":
        raise ProviderError(
            f"{provider} connection for {row.account_email or 'the mailbox'} is {row.status}; "
            "reconnect it from Settings.")
    stamp = _now(now)
    expires = ensure_utc(row.expires_at)
    token = decrypt_token(row.encrypted_access_token, material)
    if token and (expires is None or expires - _REFRESH_SKEW > stamp):
        return token
    refresh = decrypt_token(row.encrypted_refresh_token, material)
    if not refresh:
        mark_status(db, provider, row.account_email, "error",
                    "access token expired and no refresh token is stored")
        raise ProviderError(
            f"{provider} access expired and cannot be refreshed; reconnect it from Settings.")
    try:
        tokens = oauth.refresh_access_token(cfg, provider, refresh)
    except ProviderError as exc:
        mark_status(db, provider, row.account_email, "error", str(exc))
        raise
    saved = save_credential(db, material, provider=provider,
                            account_email=row.account_email, tokens=tokens,
                            scopes=row.scopes, now=stamp)
    return decrypt_token(saved.encrypted_access_token, material)


def serialize_credential(row: OAuthCredential) -> dict:
    """Public shape: no token material, ever."""
    return {
        "id": row.id,
        "provider": row.provider,
        "account_email": row.account_email,
        "scopes": [x for x in (row.scopes or "").split() if x],
        "status": row.status,
        "last_error": row.last_error or "",
        "expires_at": ensure_utc(row.expires_at).isoformat() if row.expires_at else None,
        "connected_by": row.connected_by or "",
        "created_at": ensure_utc(row.created_at).isoformat() if row.created_at else None,
        "updated_at": ensure_utc(row.updated_at).isoformat() if row.updated_at else None,
    }


__all__ = [
    "key_material", "save_credential", "get_credential", "list_credentials",
    "delete_credential", "mark_status", "access_token", "serialize_credential",
]
