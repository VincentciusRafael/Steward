"""Password hashing, signed session tokens and user management for the dashboard."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from .config import Config
from .db.engine import Database
from .db.models import AgentSetting, User, ensure_utc

ROLES = ("viewer", "operator", "admin")
ROLE_RANK = {"viewer": 1, "operator": 2, "admin": 3}
EMAIL_RE = re.compile(r"^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+$")
PBKDF2_ITERATIONS = 260_000
SESSION_KEY = "session_secret"
SESSION_COOKIE = "steward_session"


class UserExistsError(ValueError):
    pass


class UserNotFoundError(LookupError):
    pass


class UserRuleError(ValueError):
    pass


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def hash_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("password must be at least 8 characters")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${_b64e(salt)}${_b64e(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt_b64, hash_b64 = (stored or "").split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        salt, expected = _b64d(salt_b64), _b64d(hash_b64)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iters))
        return hmac.compare_digest(dk, expected)
    except (ValueError, TypeError):
        return False


def resolve_session_secret(cfg: Config, db: Database) -> str:
    """Session signing secret: from the environment, or generated once and stored in DB."""
    if cfg.session_secret:
        return cfg.session_secret
    with db.session() as s:
        row = s.get(AgentSetting, SESSION_KEY)
        if row is not None and isinstance(row.value, str) and len(row.value) >= 32:
            return row.value
    value = secrets.token_urlsafe(48)
    try:
        with db.write_lock, db.session() as s:
            row = s.get(AgentSetting, SESSION_KEY)
            if row is not None and isinstance(row.value, str) and len(row.value) >= 32:
                return row.value
            if row is None:
                s.add(AgentSetting(key=SESSION_KEY, value=value, updated_at=datetime.now(timezone.utc),
                                   updated_by="system"))
            else:
                row.value = value
                row.updated_at = datetime.now(timezone.utc)
            return value
    except IntegrityError:
        with db.session() as s:
            row = s.get(AgentSetting, SESSION_KEY)
            if row is not None and isinstance(row.value, str) and len(row.value) >= 32:
                return row.value
        raise


def password_version(user: User) -> str:
    """Short fingerprint of the password hash; changing a password revokes sessions."""
    return hashlib.sha256((user.password_hash or "").encode("utf-8")).hexdigest()[:16]


def create_session_token(user: User, secret: str, ttl_sec: int) -> str:
    now = datetime.now(timezone.utc)
    payload = {"sub": user.id, "email": user.email, "role": user.role, "name": user.name,
               "pv": password_version(user),
               "iat": int(now.timestamp()), "exp": int((now + timedelta(seconds=ttl_sec)).timestamp())}
    body = _b64e(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_session_token(token: str | None, secret: str) -> dict | None:
    if not token or "." not in token:
        return None
    body, sig = token.rsplit(".", 1)
    expected = hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(_b64d(body).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict) or not payload.get("sub"):
        return None
    try:
        exp = int(payload.get("exp", 0))
    except (TypeError, ValueError):
        return None
    if exp <= int(datetime.now(timezone.utc).timestamp()):
        return None
    return payload


def serialize_user(user: User) -> dict:
    def iso(dt):
        dt = ensure_utc(dt)
        return dt.isoformat() if dt else None
    return {"id": user.id, "email": user.email, "name": user.name, "role": user.role,
            "active": bool(user.active), "created_at": iso(user.created_at),
            "last_login_at": iso(user.last_login_at)}


def _clean_email(email: str) -> str:
    value = (email or "").strip().lower()
    if len(value) > 300 or not EMAIL_RE.match(value):
        raise UserRuleError("a valid email address is required")
    return value


def _clean_role(role: str) -> str:
    value = (role or "").strip().lower()
    if value not in ROLES:
        raise UserRuleError("role must be viewer, operator or admin")
    return value


def get_user(db: Database, user_id: str) -> User | None:
    with db.session() as s:
        return s.get(User, user_id)


def get_user_by_email(db: Database, email: str) -> User | None:
    value = (email or "").strip().lower()
    with db.session() as s:
        return s.scalars(select(User).where(User.email == value)).first()


def list_users(db: Database) -> list[User]:
    with db.session() as s:
        return list(s.scalars(select(User).order_by(User.created_at, User.email)))


def count_users(db: Database) -> int:
    with db.session() as s:
        return int(s.scalar(select(func.count()).select_from(User)) or 0)


def count_active_admins(db: Database, *, excluding: str | None = None) -> int:
    with db.session() as s:
        rows = s.scalars(select(User).where(User.role == "admin", User.active.is_(True))).all()
        return sum(1 for u in rows if u.id != excluding)


def create_user(db: Database, email: str, password: str, *, name: str = "",
                role: str = "operator") -> User:
    clean_email = _clean_email(email)
    clean_role = _clean_role(role)
    clean_name = (name or "").strip()[:200] or clean_email.split("@", 1)[0]
    try:
        pw_hash = hash_password(password)
    except ValueError as e:
        raise UserRuleError(str(e)) from None
    now = datetime.now(timezone.utc)
    user = User(id=uuid.uuid4().hex, email=clean_email, name=clean_name, role=clean_role,
                password_hash=pw_hash, active=True, created_at=now)
    try:
        with db.write_lock, db.session() as s:
            if s.scalars(select(User).where(User.email == clean_email)).first() is not None:
                raise UserExistsError(f"a user with email {clean_email} already exists")
            s.add(user)
    except IntegrityError:
        raise UserExistsError(f"a user with email {clean_email} already exists") from None
    return user


def update_user(db: Database, user_id: str, changes: dict) -> User:
    with db.write_lock, db.session() as s:
        user = s.get(User, user_id)
        if user is None:
            raise UserNotFoundError("user not found")
        new_role = user.role
        new_active = bool(user.active)
        if "role" in changes and changes["role"] is not None:
            new_role = _clean_role(changes["role"])
        if "active" in changes and changes["active"] is not None:
            if not isinstance(changes["active"], bool):
                raise UserRuleError("active must be true or false")
            new_active = changes["active"]
        if "name" in changes and changes["name"] is not None:
            if not isinstance(changes["name"], str) or len(changes["name"].strip()) > 200:
                raise UserRuleError("name must be at most 200 characters")
            user.name = changes["name"].strip() or user.email.split("@", 1)[0]
        if "password" in changes and changes["password"] not in (None, ""):
            try:
                user.password_hash = hash_password(changes["password"])
            except ValueError as e:
                raise UserRuleError(str(e)) from None
        if user.role == "admin" and user.active:
            losing_admin = new_role != "admin" or not new_active
            if losing_admin:
                others = s.scalars(
                    select(User).where(User.id != user.id, User.role == "admin",
                                       User.active.is_(True))
                ).all()
                if not others:
                    raise UserRuleError("cannot demote or deactivate the last active admin")
        user.role = new_role
        user.active = new_active
        s.flush()
        return user


def authenticate(db: Database, email: str, password: str) -> User | None:
    user = get_user_by_email(db, email)
    if user is None or not user.active:
        # Burn comparable time so a missing account is not obviously faster.
        verify_password(password or "", hash_password("timing-placeholder"))
        return None
    if not verify_password(password or "", user.password_hash):
        return None
    with db.write_lock, db.session() as s:
        row = s.get(User, user.id)
        if row is None or not row.active:
            return None
        row.last_login_at = datetime.now(timezone.utc)
        s.flush()
        return row
