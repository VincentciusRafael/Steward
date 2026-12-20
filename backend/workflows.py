"""Vercel Workflows entrypoint (`workflows:wf`)."""
from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from steward.workflows import wf  # noqa: E402

__all__ = ["wf"]
