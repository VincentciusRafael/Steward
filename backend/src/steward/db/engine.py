"""Database engine/session management. PostgreSQL in production, SQLite locally/tests."""
from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from .models import AuditState, Base, KillSwitchState


def normalize_database_url(url: str) -> str:
    """Accept Vercel/Heroku style URLs and choose the psycopg (v3) SQLAlchemy driver."""
    url = (url or "").strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


class Database:
    """Thin wrapper around an engine/session factory with shared write locking."""

    def __init__(self, url: str, *, echo: bool = False) -> None:
        self.raw_url = url
        self.url = normalize_database_url(url)
        self.is_sqlite = self.url.startswith("sqlite")
        self._sqlite_db = make_url(self.url).database if self.is_sqlite else None
        self.is_memory = self.is_sqlite and self._sqlite_db in (None, "", ":memory:")
        kwargs: dict = {"echo": echo, "future": True, "pool_pre_ping": True}
        if self.is_sqlite:
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
            if self.is_memory:
                from sqlalchemy.pool import StaticPool
                kwargs["poolclass"] = StaticPool
                kwargs["pool_pre_ping"] = False
            else:
                self._ensure_sqlite_dir()
        self.engine: Engine = create_engine(self.url, **kwargs)
        if self.is_sqlite:
            @event.listens_for(self.engine, "connect")
            def _sqlite_pragmas(dbapi_conn, _record) -> None:  # pragma: no cover - driver hook
                cur = dbapi_conn.cursor()
                try:
                    cur.execute("PRAGMA journal_mode=WAL")
                    cur.execute("PRAGMA foreign_keys=ON")
                    cur.execute("PRAGMA busy_timeout=30000")
                finally:
                    cur.close()
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False, future=True)
        # Serializes audit appends and queue claims inside one process. Postgres adds
        # row-level locking on top for multi-instance safety.
        self.write_lock = threading.RLock()
        self.init_schema()

    def _ensure_sqlite_dir(self) -> None:
        if self._sqlite_db:
            Path(self._sqlite_db).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

    def init_schema(self) -> None:
        Base.metadata.create_all(self.engine)
        with self.write_lock, self.session() as s:
            if s.get(AuditState, 1) is None:
                s.add(AuditState(id=1, last_seq=0, last_hash="0" * 64))
            if s.get(KillSwitchState, 1) is None:
                s.add(KillSwitchState(id=1, active=False, reason=""))

    @contextmanager
    def session(self) -> Iterator[Session]:
        s = self.SessionLocal()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    def dispose(self) -> None:
        self.engine.dispose()


def database_kind(db: Database) -> str:
    """Safe description for the UI (never the URL, which may contain credentials)."""
    return "sqlite" if db.is_sqlite else "postgresql"


__all__ = ["Database", "normalize_database_url", "database_kind", "select"]
