"""Database-backed kill switch (shared across serverless instances)."""
from __future__ import annotations

from datetime import datetime, timezone

from ..killswitch import Killed
from .engine import Database
from .models import KillSwitchState


class DatabaseKillSwitch:
    """Drop-in replacement for `steward.killswitch.KillSwitch` using a DB row.

    The row is re-read on every check, so pressing the kill switch in one dashboard
    request stops runs on every other serverless instance before their next sensitive
    tool call, and clearing it elsewhere takes effect immediately as well.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def _row(self, s) -> KillSwitchState:
        row = s.get(KillSwitchState, 1)
        if row is None:
            row = KillSwitchState(id=1, active=False, reason="")
            s.add(row)
            s.flush()
        return row

    def is_active(self) -> bool:
        with self.db.session() as s:
            return bool(self._row(s).active)

    def raise_if_active(self) -> None:
        with self.db.session() as s:
            row = self._row(s)
            if row.active:
                raise Killed(row.reason or "kill switch")

    def trigger(self, reason: str = "manual", persist: bool = True,
                by: str = "system") -> None:
        with self.db.write_lock, self.db.session() as s:
            row = self._row(s)
            row.active = True
            row.reason = (reason or "kill switch")[:300]
            row.updated_by = by[:200]
            row.updated_at = datetime.now(timezone.utc)

    def clear(self, by: str = "system") -> None:
        with self.db.write_lock, self.db.session() as s:
            row = self._row(s)
            row.active = False
            row.reason = ""
            row.updated_by = by[:200]
            row.updated_at = datetime.now(timezone.utc)

    def reason(self) -> str:
        with self.db.session() as s:
            return self._row(s).reason or "kill switch"

    def state(self) -> dict:
        with self.db.session() as s:
            row = self._row(s)
            updated = row.updated_at
            if updated is not None and updated.tzinfo is None:
                updated = updated.replace(tzinfo=timezone.utc)
            return {"active": bool(row.active), "reason": row.reason or "",
                    "updated_at": updated.isoformat() if updated else None,
                    "updated_by": row.updated_by or ""}

    def install_signal_handlers(self) -> None:
        # Signal handling is only meaningful for long-lived CLI processes; the DB state
        # is authoritative in serverless mode.
        return None
