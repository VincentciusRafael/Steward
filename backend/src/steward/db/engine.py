"""Database engine/session management. PostgreSQL in production, SQLite locally/tests."""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import Column

from .models import AuditState, Base, KillSwitchState

log = logging.getLogger("steward.db")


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
        # create_all() only creates missing tables; it never adds new columns to an
        # existing one, so a database provisioned from an older schema (or from
        # backend/sql/schema.sql) would make the ORM queries fail at runtime.
        self.sync_schema()

    def missing_schema(self) -> dict:
        """Tables/columns the ORM expects but the database does not have yet."""
        inspector = inspect(self.engine)
        existing = set(inspector.get_table_names())
        missing_tables: list[str] = []
        missing_columns: dict[str, list[str]] = {}
        for table in Base.metadata.sorted_tables:
            if table.name not in existing:
                missing_tables.append(table.name)
                continue
            present = {col["name"] for col in inspector.get_columns(table.name)}
            absent = [col.name for col in table.columns if col.name not in present]
            if absent:
                missing_columns[table.name] = absent
        return {"missing_tables": missing_tables, "missing_columns": missing_columns}

    def sync_schema(self) -> dict:
        """Repair additive schema drift (missing columns and indexes) in place.

        Only columns that can be added safely are created: nullable columns, or ones
        with a literal/server default. Nothing is ever dropped, renamed or rewritten,
        so existing rows and tables are preserved. Destructive changes still require
        an intentional Alembic migration.
        """
        added: list[str] = []
        skipped: list[str] = []
        failed: list[str] = []
        inspector = inspect(self.engine)
        existing = set(inspector.get_table_names())
        preparer = self.engine.dialect.identifier_preparer
        for table in Base.metadata.sorted_tables:
            if table.name not in existing:
                continue
            present = {col["name"] for col in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in present:
                    continue
                default_sql = _literal_default_sql(column)
                if not column.nullable and default_sql is None:
                    skipped.append(f"{table.name}.{column.name}")
                    log.warning(
                        "schema drift: %s.%s is missing and cannot be added "
                        "automatically (NOT NULL without a default); run Alembic",
                        table.name, column.name)
                    continue
                ddl = (f"ALTER TABLE {preparer.quote(table.name)} "
                       f"ADD COLUMN {preparer.quote(column.name)} "
                       f"{column.type.compile(dialect=self.engine.dialect)}")
                if default_sql is not None:
                    ddl += f" DEFAULT {default_sql}"
                if not column.nullable:
                    ddl += " NOT NULL"
                try:
                    with self.engine.begin() as conn:
                        conn.execute(text(ddl))
                except Exception:  # noqa: BLE001 - another instance may race us
                    now_present = {c["name"] for c in inspect(self.engine).get_columns(table.name)}
                    if column.name in now_present:
                        continue
                    failed.append(f"{table.name}.{column.name}")
                    log.exception("schema drift: could not add column %s.%s",
                                  table.name, column.name)
                    continue
                added.append(f"{table.name}.{column.name}")
                log.warning("schema drift repaired: added column %s.%s",
                            table.name, column.name)
        # Indexes are tied to their table, so create_all() also skipped them for
        # pre-existing tables. Recreate any that are missing (never drops any).
        for table in Base.metadata.sorted_tables:
            if table.name not in existing or not table.indexes:
                continue
            try:
                present_indexes = {ix["name"] for ix in inspector.get_indexes(table.name)}
            except Exception:  # noqa: BLE001 - leave indexes alone if inspection fails
                log.exception("schema drift: could not inspect indexes for %s", table.name)
                continue
            for index in table.indexes:
                if index.name in present_indexes:
                    continue
                try:
                    index.create(self.engine)
                except Exception:  # noqa: BLE001 - an index is an optimization
                    log.exception("schema drift: could not create index %s", index.name)
        return {"added": added, "skipped": skipped, "failed": failed}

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


def _literal_default_sql(column: Column) -> str | None:
    """A SQL literal for a column default, or None when it is not safely expressible."""
    server = column.server_default
    if server is not None:
        arg = getattr(server, "arg", None)
        if arg is not None:
            return str(arg)
    default = column.default
    if default is None or getattr(default, "is_callable", False):
        return None
    value = getattr(default, "arg", None)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return None


def database_kind(db: Database) -> str:
    """Safe description for the UI (never the URL, which may contain credentials)."""
    return "sqlite" if db.is_sqlite else "postgresql"


def schema_status(db: Database) -> dict:
    """A public-safe summary of schema readiness (names stay in the server log)."""
    missing = db.missing_schema()
    return {
        "current": not missing["missing_tables"] and not missing["missing_columns"],
        "missing_tables": len(missing["missing_tables"]),
        "missing_columns": sum(len(cols) for cols in missing["missing_columns"].values()),
    }


__all__ = ["Database", "normalize_database_url", "database_kind", "schema_status", "select"]
