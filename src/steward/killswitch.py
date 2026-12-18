"""Kill switch: one action stops everything, immediately, mid-run."""
from __future__ import annotations

import json
import signal
import threading
import time
from datetime import datetime, timezone

from .config import Config
from .ics import atomic_write


class Killed(Exception):
    """Raised when the kill switch is active. Pending tool calls are not executed."""


class KillSwitch:
    """Local KILL file / in-process flag, plus an optional remote command channel.

    The remote store is polled at most once per `remote_ttl` seconds so a run does
    not hit the database on every tool call. A store outage keeps the last answer.
    """

    def __init__(self, cfg: Config, store=None, remote_ttl: float = 2.0) -> None:
        self.file = cfg.kill_file
        self._flag = threading.Event()
        self._store = store
        self._ttl = remote_ttl
        self._remote_checked = float("-inf")
        self._remote_active = False
        self._remote_reason = ""

    # --- remote command channel ------------------------------------------
    def _poll_remote(self) -> None:
        if self._store is None:
            return
        now = time.monotonic()
        if now - self._remote_checked < self._ttl:
            return
        self._remote_checked = now
        try:
            cmd = self._store.latest_command()
        except Exception:                   # store unreachable: keep the last answer
            return
        self._remote_active = bool(cmd and cmd.get("action") == "kill")
        self._remote_reason = str(cmd.get("reason", "")) if self._remote_active else ""

    def _request_remote(self, action: str, reason: str) -> None:
        if self._store is None:
            return
        try:
            self._store.request(action, reason)
        except Exception:                   # a local kill must work without the store
            pass

    # --- public API -------------------------------------------------------
    def is_active(self) -> bool:
        self._poll_remote()
        return self._flag.is_set() or self.file.exists() or self._remote_active

    def raise_if_active(self) -> None:
        if self.is_active():
            raise Killed(self.reason())

    def trigger(self, reason: str = "manual", persist: bool = True) -> None:
        self._flag.set()
        if persist:
            atomic_write(self.file, json.dumps(
                {"reason": reason, "ts": datetime.now(timezone.utc).isoformat()}))
            self._request_remote("kill", reason)

    def clear(self) -> None:
        self._flag.clear()
        self.file.unlink(missing_ok=True)
        self._remote_active = False
        self._remote_checked = float("-inf")
        self._request_remote("resume", "cleared")

    def reason(self) -> str:
        local = self._local_reason()
        self._poll_remote()
        if self._remote_active:
            return self._remote_reason or "kill switch (remote)"
        return local

    def _local_reason(self) -> str:
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "kill switch"
        return data.get("reason", "kill switch") if isinstance(data, dict) else "kill switch"

    def install_signal_handlers(self) -> None:
        """Ctrl-C and SIGTERM stop the agent in-process (not persisted)."""
        def handler(signum, frame):          # noqa: ARG001
            self._flag.set()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, handler)
            except ValueError:               # not in the main thread
                pass
