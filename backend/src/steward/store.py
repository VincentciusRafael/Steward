"""Optional shared store for a dashboard hosted outside the agent's machine.

The agent keeps its local files as the source of truth. When a store is
configured, each finished run also publishes a dashboard snapshot and its trace
here, and the dashboard can write kill/resume requests that the agent polls.

Off by default. Enable with one of:
  STEWARD_DATABASE_URL=postgresql://...   (Postgres, e.g. Vercel Postgres/Neon)
  STEWARD_STORE_PATH=path/to/store.db    (SQLite, for local use and tests)
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .config import Config


class StoreError(Exception):
    """The shared store is misconfigured or unreachable."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dump(doc) -> str:
    return json.dumps(doc, ensure_ascii=False)


def _load(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return None


_SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY, value TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS traces (
    run_id TEXT PRIMARY KEY, value TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS commands (
    id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL,
    reason TEXT NOT NULL, ts TEXT NOT NULL);
"""

_POSTGRES_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS state ("
    " key TEXT PRIMARY KEY, value TEXT NOT NULL, updated TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS traces ("
    " run_id TEXT PRIMARY KEY, value TEXT NOT NULL, updated TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS commands ("
    " id BIGSERIAL PRIMARY KEY, action TEXT NOT NULL,"
    " reason TEXT NOT NULL, ts TEXT NOT NULL)",
)

ACTIONS = ("kill", "resume")


class Store:
    """Minimal key/value surface shared by the SQLite and Postgres backends."""

    P = "?"

    def _exec(self, sql: str, params: tuple = ()) -> None:
        raise NotImplementedError

    def _one(self, sql: str, params: tuple = ()) -> tuple | None:
        raise NotImplementedError

    def put_state(self, doc: dict) -> None:
        self._exec(f"INSERT INTO state(key, value, updated) VALUES({self.P}, {self.P}, {self.P}) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated=excluded.updated",
                   ("dashboard", _dump(doc), _now()))

    def get_state(self) -> dict | None:
        row = self._one(f"SELECT value FROM state WHERE key = {self.P}", ("dashboard",))
        doc = _load(row[0]) if row else None
        return doc if isinstance(doc, dict) else None

    def put_trace(self, run_id: str, events: list) -> None:
        self._exec(f"INSERT INTO traces(run_id, value, updated) VALUES({self.P}, {self.P}, {self.P}) "
                   "ON CONFLICT(run_id) DO UPDATE SET value=excluded.value, updated=excluded.updated",
                   (run_id, _dump(events), _now()))

    def get_trace(self, run_id: str) -> list | None:
        row = self._one(f"SELECT value FROM traces WHERE run_id = {self.P}", (run_id,))
        doc = _load(row[0]) if row else None
        return doc if isinstance(doc, list) else None

    def request(self, action: str, reason: str) -> None:
        if action not in ACTIONS:
            raise ValueError(f"unknown dashboard action {action!r}")
        self._exec(f"INSERT INTO commands(action, reason, ts) VALUES({self.P}, {self.P}, {self.P})",
                   (action, str(reason)[:200], _now()))

    def latest_command(self) -> dict | None:
        row = self._one("SELECT action, reason, ts FROM commands ORDER BY id DESC LIMIT 1")
        return {"action": row[0], "reason": row[1], "ts": row[2]} if row else None


class SqliteStore(Store):
    """SQLite backend: standard library only, useful for local dev and tests."""

    P = "?"

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(_SQLITE_SCHEMA)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _exec(self, sql: str, params: tuple = ()) -> None:
        with self._conn() as c:
            c.execute(sql, params)

    def _one(self, sql: str, params: tuple = ()) -> tuple | None:
        with self._conn() as c:
            return c.execute(sql, params).fetchone()


class PostgresStore(Store):
    """Postgres backend (Vercel Postgres, Neon, ...). Needs the optional psycopg."""

    P = "%s"

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._ready = False

    @contextmanager
    def _conn(self):
        try:
            import psycopg
        except ImportError:
            raise StoreError("psycopg is not installed: pip install 'psycopg[binary]'") from None
        try:
            conn = psycopg.connect(self.dsn, connect_timeout=3)
        except Exception as e:                      # connection refused, bad dsn, ...
            raise StoreError(f"cannot reach the store: {type(e).__name__}") from None
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _ensure(self) -> None:
        if self._ready:
            return
        with self._conn() as c:
            for stmt in _POSTGRES_SCHEMA:
                c.execute(stmt)
        self._ready = True

    def _exec(self, sql: str, params: tuple = ()) -> None:
        self._ensure()
        with self._conn() as c:
            c.execute(sql, params)

    def _one(self, sql: str, params: tuple = ()) -> tuple | None:
        self._ensure()
        with self._conn() as c:
            return c.execute(sql, params).fetchone()


def make_store(cfg: Config) -> Store | None:
    """The configured store, or None when the agent runs fully locally."""
    if cfg.database_url:
        return PostgresStore(cfg.database_url)
    if cfg.store_path:
        return SqliteStore(cfg.store_path)
    return None
