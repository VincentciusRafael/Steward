"""Persistent throttling/lockout for authentication endpoints.

An in-process dict resets whenever a serverless instance is recycled and is not shared by
concurrent workers, so a password guesser could simply hit a fresh instance. These helpers
keep the counters in the database instead.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete

from .db.engine import Database
from .db.models import ThrottleBucket, ensure_utc


def _now() -> datetime:
    return datetime.now(timezone.utc)


def retry_after(db: Database, kind: str, key: str, *, limit: int,
                window_sec: int) -> int | None:
    """Seconds to wait when `key` is locked or over the limit, else None."""
    now = _now()
    with db.session() as s:
        row = s.get(ThrottleBucket, {"key": key, "kind": kind})
        if row is None:
            return None
        locked = ensure_utc(row.locked_until)
        if locked is not None and locked > now:
            return max(1, int((locked - now).total_seconds() + 0.999))
        start = ensure_utc(row.window_start)
        if row.count >= limit and start is not None:
            elapsed = (now - start).total_seconds()
            if elapsed < window_sec:
                return max(1, int(window_sec - elapsed))
    return None


def record_failure(db: Database, kind: str, key: str, *, limit: int,
                   window_sec: int, lock_sec: int) -> None:
    """Count one failure; lock the key once the window limit is reached."""
    now = _now()
    with db.write_lock, db.session() as s:
        row = s.get(ThrottleBucket, {"key": key, "kind": kind})
        if row is None:
            row = ThrottleBucket(key=key, kind=kind, window_start=now, count=0)
            s.add(row)
            s.flush()
        start = ensure_utc(row.window_start) or now
        if now - start >= timedelta(seconds=window_sec):
            row.window_start, row.count, row.locked_until = now, 0, None
        row.count += 1
        if row.count >= limit:
            row.locked_until = now + timedelta(seconds=lock_sec)
        row.updated_at = now
        s.flush()


def clear(db: Database, kind: str, key: str) -> None:
    with db.write_lock, db.session() as s:
        s.execute(delete(ThrottleBucket).where(ThrottleBucket.kind == kind,
                                              ThrottleBucket.key == key))


def clear_all(db: Database) -> None:
    with db.write_lock, db.session() as s:
        s.execute(delete(ThrottleBucket))


__all__ = ["retry_after", "record_failure", "clear", "clear_all"]
