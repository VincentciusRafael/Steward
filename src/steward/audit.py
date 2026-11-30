"""Append-only, hash-chained audit log (one JSON object per line)."""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .security import redact_obj

GENESIS = "0" * 64


def _hash(rec: dict) -> str:
    body = {k: v for k, v in rec.items() if k != "hash"}
    blob = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, path: Path, secrets: set[str] | frozenset[str] = frozenset()) -> None:
        self.path = path
        self.secrets = secrets
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._seq, self._last = self._tail()

    def _tail(self) -> tuple[int, str]:
        if not self.path.is_file():
            return 0, GENESIS
        last = None
        with self.path.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    last = line
        if last is None:
            return 0, GENESIS
        rec = json.loads(last)
        return rec["seq"], rec["hash"]

    def append(self, run_id: str, type_: str, data: dict | None = None) -> dict:
        with self._lock:
            self._seq += 1
            rec = {"seq": self._seq,
                   "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                   "run_id": run_id, "type": type_,
                   "data": redact_obj(data or {}, self.secrets), "prev": self._last}
            rec["hash"] = _hash(rec)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self._last = rec["hash"]
            return rec

    def events(self, run_id: str | None = None) -> list[dict]:
        if not self.path.is_file():
            return []
        out = []
        with self.path.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    rec = json.loads(line)
                    if run_id is None or rec["run_id"] == run_id:
                        out.append(rec)
        return out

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
        return sum(1 for r in self.events()
                   if r["type"] == "tool_result" and r["data"].get("tool") == tool
                   and r["data"].get("ok") and datetime.fromisoformat(r["ts"]) >= cutoff)
