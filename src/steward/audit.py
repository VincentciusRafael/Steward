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


def _record(line: str) -> dict | None:
    """One audit line as a dict, or None if it is not a JSON object (torn write, edit)."""
    try:
        rec = json.loads(line)
    except ValueError:
        return None
    return rec if isinstance(rec, dict) else None


def _is_record(rec: dict | None) -> bool:
    return (isinstance(rec, dict) and isinstance(rec.get("seq"), int)
            and isinstance(rec.get("hash"), str))


class AuditLog:
    def __init__(self, path: Path, secrets: set[str] | frozenset[str] = frozenset()) -> None:
        self.path = path
        self.secrets = secrets
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._seq, self._last = self._tail()

    def _tail(self) -> tuple[int, str]:
        """Sequence and hash of the last readable record. A torn or edited line is
        ignored here (and reported by `verify`) so the agent can still start."""
        if not self.path.is_file():
            return 0, GENESIS
        last: dict | None = None
        with self.path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                rec = _record(line)
                if _is_record(rec):
                    last = rec
        if last is None:
            return 0, GENESIS
        return last["seq"], last["hash"]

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
                if not line.strip():
                    continue
                rec = _record(line)
                if rec is None or "run_id" not in rec:   # unreadable line: verify() reports it
                    continue
                if run_id is None or rec["run_id"] == run_id:
                    out.append(rec)
        return out

    def verify(self) -> tuple[bool, int | None, int]:
        """Return (ok, first_bad_seq, number_of_events). Never raises on a corrupt line."""
        if not self.path.is_file():
            return True, None, 0
        prev, expected, n = GENESIS, 1, 0
        with self.path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                n += 1
                rec = _record(line)
                if rec is None:
                    return False, expected, n
                seq = rec.get("seq")
                if (not isinstance(seq, int) or seq != expected
                        or rec.get("prev") != prev or rec.get("hash") != _hash(rec)):
                    return False, seq if isinstance(seq, int) else expected, n
                prev, expected = rec["hash"], expected + 1
        return True, None, n

    def count_recent(self, tool: str, seconds: int) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=seconds)
        recent = 0
        for r in self.events():
            if r.get("type") != "tool_result":
                continue
            data = r.get("data") or {}
            if data.get("tool") != tool or not data.get("ok"):
                continue
            try:
                ts = datetime.fromisoformat(r["ts"])
            except (KeyError, ValueError):
                continue
            if ts >= cutoff:
                recent += 1
        return recent
