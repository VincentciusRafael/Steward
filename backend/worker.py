"""Vercel entrypoint for the Steward queue worker subscriber.

`[[tool.vercel.subscribers]] entrypoint = "worker"` imports this module; the
`@subscribe(topic=...)` handler is registered by `steward.worker`.
"""
from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from steward import worker as _worker  # noqa: E402,F401  (import registers subscriber)

# Re-export the decorated handler for runtimes that look up an attribute by module name.
handle_steward_job = _worker.handle_steward_job  # noqa: E402

__all__ = ["handle_steward_job"]
