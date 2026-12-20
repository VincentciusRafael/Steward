"""The auth throttle is persisted in the database, not process memory."""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "backend" / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from sqlalchemy import update  # noqa: E402

from steward import throttle  # noqa: E402
from steward.db.engine import Database
from steward.db.models import ThrottleBucket


class ThrottleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.url = f"sqlite:///{(Path(self._tmp.name) / 'throttle.db').as_posix()}"
        self.db = Database(self.url)
        self.addCleanup(self.db.dispose)

    def _check(self, db=None) -> int | None:
        return throttle.retry_after(db or self.db, "login", "user|ip", limit=3, window_sec=60)

    def _fail(self, db=None) -> None:
        throttle.record_failure(db or self.db, "login", "user|ip", limit=3,
                                window_sec=60, lock_sec=60)

    def test_limit_locks_and_clear_resets(self):
        self.assertIsNone(self._check())
        self._fail()
        self._fail()
        self.assertIsNone(self._check())
        self._fail()                       # third failure reaches the limit
        wait = self._check()
        self.assertIsNotNone(wait)
        self.assertGreaterEqual(wait, 1)
        throttle.clear(self.db, "login", "user|ip")
        self.assertIsNone(self._check())

    def test_lock_survives_a_new_database_instance(self):
        for _ in range(3):
            self._fail()
        self.db.dispose()
        again = Database(self.url)         # simulates a restarted worker
        self.addCleanup(again.dispose)
        self.assertIsNotNone(self._check(again))

    def test_expired_window_resets_the_counter(self):
        self._fail()
        self._fail()
        with self.db.write_lock, self.db.session() as s:
            s.execute(update(ThrottleBucket).values(
                window_start=datetime.now(timezone.utc) - timedelta(seconds=120),
                locked_until=None))
        self.assertIsNone(self._check())
        self._fail()
        self.assertIsNone(self._check())   # count restarted at 1, below the limit


if __name__ == "__main__":
    unittest.main()
