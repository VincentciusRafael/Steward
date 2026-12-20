"""PostgreSQL-backed audit log that preserves the exact hash-chain format.

The canonical record and hash function are shared with the original JSONL audit log
(`steward.audit._hash`), so existing audit files can be imported without breaking
`verify()` and old tools can still validate exported records.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from ..audit import GENESIS, _hash
from ..security import redact_obj
from .engine import Database
from .models import AuditEvent, AuditState


def _rec(row: AuditEvent) -> dict:
    return {
        "seq": row.seq, "ts": row.ts, "run_id": row.run_id, "type": row.type,
        "data": row.data or {}, "prev": row.prev, "hash": row.hash,
    }


class DatabaseAuditLog:
    """Same interface as `steward.audit.AuditLog`, backed by SQL rows."""

    def __init__(self, db: Database, secrets: set[str] | frozenset[str] = frozenset()) -> None:
        self.db = db
        self.secrets = secrets
        self._lock = db.write_lock

    def append(self, run_id: str, type_: str, data: dict | None = None) -> dict:
        with self._lock, self.db.session() as s:
            state = s.execute(
                select(AuditState).where(AuditState.id == 1).with_for_update()
            ).scalar_one_or_none()
            if state is None:
                state = AuditState(id=1, last_seq=0, last_hash=GENESIS)
                s.add(state)
                s.flush()
            seq = state.last_seq + 1
            ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            safe_data = redact_obj(data or {}, self.secrets)
            rec = {"seq": seq, "ts": ts, "run_id": run_id, "type": type_,
                   "data": safe_data, "prev": state.last_hash}
            rec["hash"] = _hash(rec)
            s.add(AuditEvent(seq=seq, ts=ts, run_id=run_id, type=type_, data=safe_data,
                             prev=rec["prev"], hash=rec["hash"]))
            state.last_seq = seq
            state.last_hash = rec["hash"]
            return rec

    def events(self, run_id: str | None = None) -> list[dict]:
        with self.db.session() as s:
            stmt = select(AuditEvent).order_by(AuditEvent.seq)
            if run_id is not None:
                stmt = stmt.where(AuditEvent.run_id == run_id)
            return [_rec(r) for r in s.scalars(stmt)]

    def verify(self) -> tuple[bool, int | None, int]:
        """Return (ok, first_bad_seq, number_of_events)."""
        prev, n = GENESIS, 0
        for rec in self.events():
            n += 1
            if rec["prev"] != prev or rec["hash"] != _hash(rec):
                return False, rec["seq"], n
            prev = rec["hash"]
        return True, None, n

    def count_recent(self, tool: str, seconds: int) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=seconds)
        with self.db.session() as s:
            rows = s.scalars(
                select(AuditEvent).where(AuditEvent.type == "tool_result")
            )
            count = 0
            for r in rows:
                d = r.data or {}
                if d.get("tool") != tool or not d.get("ok"):
                    continue
                try:
                    ts = datetime.fromisoformat(r.ts)
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                except ValueError:
                    continue
                if ts >= cutoff:
                    count += 1
            return count

    def import_records(self, records: list[dict]) -> int:
        """Import already-chained audit records (e.g. from audit.jsonl) if DB is empty."""
        with self._lock, self.db.session() as s:
            state = s.execute(
                select(AuditState).where(AuditState.id == 1).with_for_update()
            ).scalar_one_or_none()
            if state is None:
                state = AuditState(id=1, last_seq=0, last_hash=GENESIS)
                s.add(state)
                s.flush()
            if state.last_seq > 0:
                return 0
            prev = GENESIS
            imported = 0
            for rec in records:
                if rec.get("prev") != prev or rec.get("hash") != _hash({k: v for k, v in rec.items() if k != "hash"}):
                    raise ValueError(f"audit record seq {rec.get('seq')} does not chain")
                s.add(AuditEvent(seq=int(rec["seq"]), ts=str(rec["ts"]), run_id=str(rec["run_id"]),
                                 type=str(rec["type"]), data=redact_obj(rec.get("data") or {}, self.secrets),
                                 prev=rec["prev"], hash=rec["hash"]))
                state.last_seq = int(rec["seq"])
                state.last_hash = rec["hash"]
                prev = rec["hash"]
                imported += 1
            return imported


class AuditAppender:
    """Tiny helper used by API control actions so they are chained in the same log."""

    def __init__(self, audit: DatabaseAuditLog) -> None:
        self.audit = audit
        self._lock = threading.Lock()

    def control(self, action: str, actor: str, **data) -> dict:
        payload = {"action": action, "by": actor, **data}
        return self.audit.append("control", "control", payload)
