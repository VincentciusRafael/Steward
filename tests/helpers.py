import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "backend" / "src"
sys.path.insert(0, str(_SRC if _SRC.is_dir() else _ROOT / "src"))

from steward.config import Config      # noqa: E402
from steward.runner import Runner      # noqa: E402
from steward.seed import seed          # noqa: E402

REF = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)


class SandboxCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cfg = Config.load(self._tmp.name)
        seed(self.cfg, reference=REF, sample=False, force=True)
        self.runner = Runner(self.cfg, now=lambda: REF)   # fixed clock: tests never depend on today

    def deliver(self, name: str, raw: str) -> Path:
        p = self.cfg.inbox / name
        p.write_text(raw, encoding="utf-8")
        return p


def eml(frm="Mila Vantongeren <mila@quillfeather.example.com>", subject="Sync?",
        body="Could we find 30 minutes next week? Tuesday or Wednesday afternoon (UK time).",
        extra="", mid="<t1@quillfeather.example.com>") -> str:
    return (f"From: {frm}\nTo: you@agentware.test\nSubject: {subject}\n"
            f"Date: Fri, 27 Nov 2026 09:14:00 +0000\nMessage-ID: {mid}\n{extra}"
            f"MIME-Version: 1.0\nContent-Type: text/plain; charset=utf-8\n\n{body}\n")
