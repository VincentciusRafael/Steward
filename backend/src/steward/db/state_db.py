"""Database-backed processed-message state with claims for idempotent processing."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .engine import Database
from .models import ProcessedMessage, ensure_utc

PROCESSING = "processing"


class DatabaseState:
    """Matches the file `State` interface (`seen`, `mark`) plus crash-safe claims."""

    def __init__(self, db: Database, lease_seconds: int = 600) -> None:
        self.db = db
        self.lease = timedelta(seconds=lease_seconds)

    def seen(self, mid: str) -> bool:
        with self.db.session() as s:
            row = s.get(ProcessedMessage, mid)
            return bool(row and row.outcome != PROCESSING)

    def outcome(self, mid: str) -> str | None:
        with self.db.session() as s:
            row = s.get(ProcessedMessage, mid)
            return row.outcome if row else None

    def claim(self, mid: str, run_id: str) -> bool:
        now = datetime.now(timezone.utc)
        with self.db.write_lock, self.db.session() as s:
            row = s.get(ProcessedMessage, mid)
            if row is None:
                s.add(ProcessedMessage(message_id=mid, outcome=PROCESSING, run_id=run_id,
                                       claimed_at=now))
                return True
            if row.outcome == PROCESSING:
                claimed = ensure_utc(row.claimed_at)
                if claimed is None or now - claimed > self.lease:
                    row.run_id = run_id
                    row.claimed_at = now
                    return True
                return False
            return False

    def release(self, mid: str, run_id: str) -> None:
        with self.db.write_lock, self.db.session() as s:
            row = s.get(ProcessedMessage, mid)
            if row is not None and row.outcome == PROCESSING and row.run_id == run_id:
                s.delete(row)

    def mark(self, mid: str, outcome: str) -> None:
        now = datetime.now(timezone.utc)
        with self.db.write_lock, self.db.session() as s:
            row = s.get(ProcessedMessage, mid)
            if row is None:
                s.add(ProcessedMessage(message_id=mid, outcome=outcome, run_id="", processed_at=now))
            else:
                row.outcome = outcome
                row.processed_at = now

    def forget(self, mid: str) -> None:
        """Remove a held message's processed marker so an approved human review can rerun it."""
        with self.db.write_lock, self.db.session() as s:
            row = s.get(ProcessedMessage, mid)
            if row is not None and row.outcome == "held":
                s.delete(row)
