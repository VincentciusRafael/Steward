"""Kill switch: one action stops everything, immediately, mid-run."""
from __future__ import annotations

import json
import signal
import threading
from datetime import datetime, timezone

from .config import Config
from .ics import atomic_write


class Killed(Exception):
    """Raised when the kill switch is active. Pending tool calls are not executed."""


class KillSwitch:
    def __init__(self, cfg: Config) -> None:
        self.file = cfg.kill_file
        self._flag = threading.Event()

    def is_active(self) -> bool:
        return self._flag.is_set() or self.file.exists()

    def raise_if_active(self) -> None:
        if self.is_active():
            raise Killed(self.reason())

    def trigger(self, reason: str = "manual", persist: bool = True) -> None:
        self._flag.set()
        if persist:
            atomic_write(self.file, json.dumps(
                {"reason": reason, "ts": datetime.now(timezone.utc).isoformat()}))

    def clear(self) -> None:
        self._flag.clear()
        self.file.unlink(missing_ok=True)

    def reason(self) -> str:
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
