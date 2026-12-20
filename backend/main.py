"""Vercel entrypoint (`main:app`): the Steward Control Dashboard FastAPI app."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from steward.api import create_app  # noqa: E402

app = create_app()

__all__ = ["app"]
