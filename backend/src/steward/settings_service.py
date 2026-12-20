"""Runtime settings stored in the database, layered over environment defaults.

Only operational settings are stored. API keys, session secrets and database URLs
are read from the environment and are never written to or returned by this module.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import select

from .config import Config
from .db.engine import Database
from .db.models import AgentSetting
from .ics import zone

SETTING_KEYS = (
    "owner_name", "owner_address", "default_timezone", "max_steps", "run_timeout_sec",
    "max_replies_per_hour", "max_bookings_per_day", "allow_first_contact", "poll_sec",
    "llm_provider", "llm_model", "price_in_per_mtok", "price_out_per_mtok",
)
_INT_KEYS = {"max_steps", "max_replies_per_hour", "max_bookings_per_day"}
_FLOAT_KEYS = {"run_timeout_sec", "poll_sec", "price_in_per_mtok", "price_out_per_mtok"}
_BOOL_KEYS = {"allow_first_contact"}
_EMAIL = re.compile(r"^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+$")
AGENT_STATE_KEY = "agent_state"


def defaults(cfg: Config) -> dict:
    return {
        "owner_name": cfg.owner_name,
        "owner_address": cfg.owner_address,
        "default_timezone": cfg.default_timezone,
        "max_steps": cfg.max_steps,
        "run_timeout_sec": cfg.run_timeout_sec,
        "max_replies_per_hour": cfg.max_replies_per_hour,
        "max_bookings_per_day": cfg.max_bookings_per_day,
        "allow_first_contact": cfg.allow_first_contact,
        "poll_sec": cfg.poll_sec,
        "llm_provider": cfg.llm_provider,
        "llm_model": cfg.llm_model,
        "price_in_per_mtok": cfg.price_in_per_mtok,
        "price_out_per_mtok": cfg.price_out_per_mtok,
    }


def _coerce(key: str, value):
    if key in _INT_KEYS:
        if isinstance(value, bool):
            raise ValueError(f"{key} must be an integer")
        value = int(value)
    elif key in _FLOAT_KEYS:
        if isinstance(value, bool):
            raise ValueError(f"{key} must be a number")
        value = float(value)
    elif key in _BOOL_KEYS:
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
    elif key in ("owner_name", "owner_address", "default_timezone", "llm_provider", "llm_model"):
        if not isinstance(value, str):
            raise ValueError(f"{key} must be a string")
        value = value.strip()
    return value


def validate_setting(key: str, value):
    if key not in SETTING_KEYS:
        raise ValueError(f"unknown setting {key!r}")
    value = _coerce(key, value)
    if key == "owner_name" and not (1 <= len(value) <= 120):
        raise ValueError("owner_name must be 1-120 characters")
    if key == "owner_address" and not _EMAIL.match(value):
        raise ValueError("owner_address must be an email address")
    if key == "default_timezone":
        zone(value)
    if key == "max_steps" and not (1 <= value <= 50):
        raise ValueError("max_steps must be between 1 and 50")
    if key == "run_timeout_sec" and not (1 <= value <= 300):
        raise ValueError("run_timeout_sec must be between 1 and 300 seconds")
    if key == "max_replies_per_hour" and not (0 <= value <= 1000):
        raise ValueError("max_replies_per_hour must be between 0 and 1000")
    if key == "max_bookings_per_day" and not (0 <= value <= 1000):
        raise ValueError("max_bookings_per_day must be between 0 and 1000")
    if key == "poll_sec" and not (0.1 <= value <= 3600):
        raise ValueError("poll_sec must be between 0.1 and 3600 seconds")
    if key == "llm_provider" and value not in ("mock", "anthropic"):
        raise ValueError("llm_provider must be mock or anthropic")
    if key == "llm_model" and not (1 <= len(value) <= 100):
        raise ValueError("llm_model must be 1-100 characters")
    if key in ("price_in_per_mtok", "price_out_per_mtok") and not (0 <= value <= 10000):
        raise ValueError(f"{key} must be between 0 and 10000")
    return value


def stored_settings(db: Database) -> dict:
    out: dict = {}
    with db.session() as s:
        rows = s.scalars(select(AgentSetting))
        for row in rows:
            if row.key in SETTING_KEYS:
                try:
                    out[row.key] = validate_setting(row.key, row.value)
                except (ValueError, TypeError):
                    continue
    return out


def get_settings(db: Database, cfg: Config) -> dict:
    values = defaults(cfg)
    values.update(stored_settings(db))
    return values


def effective_config(cfg: Config, db: Database) -> Config:
    return cfg.with_overrides(**stored_settings(db))


def update_settings(db: Database, updates: dict, actor: str = "system") -> dict:
    clean: dict = {}
    for key, value in updates.items():
        clean[key] = validate_setting(key, value)
    now = datetime.now(timezone.utc)
    with db.write_lock, db.session() as s:
        for key, value in clean.items():
            row = s.get(AgentSetting, key)
            if row is None:
                s.add(AgentSetting(key=key, value=value, updated_at=now, updated_by=actor[:200]))
            else:
                row.value = value
                row.updated_at = now
                row.updated_by = actor[:200]
    return clean


def get_agent_state(db: Database) -> str:
    with db.session() as s:
        row = s.get(AgentSetting, AGENT_STATE_KEY)
        if row and row.value in ("running", "paused", "killed"):
            return row.value
    return "running"


def set_agent_state(db: Database, state: str, actor: str = "system") -> None:
    if state not in ("running", "paused", "killed"):
        raise ValueError("invalid agent state")
    now = datetime.now(timezone.utc)
    with db.write_lock, db.session() as s:
        row = s.get(AgentSetting, AGENT_STATE_KEY)
        if row is None:
            s.add(AgentSetting(key=AGENT_STATE_KEY, value=state, updated_at=now, updated_by=actor[:200]))
        else:
            row.value = state
            row.updated_at = now
            row.updated_by = actor[:200]
