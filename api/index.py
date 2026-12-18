"""Vercel entrypoint for the Steward dashboard (remote store mode).

The agent keeps running where the mailbox is. This deployment only serves its
dashboard, backed by the shared store. Required environment variables:
  STEWARD_DATABASE_URL     Postgres connection string (Vercel Postgres/Neon)
  STEWARD_DASHBOARD_TOKEN  password for the dashboard's HTTP Basic auth
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from steward.config import Config            # noqa: E402
from steward.dashboard import make_handler  # noqa: E402
from steward.store import make_store        # noqa: E402

_cfg = Config.load(os.environ.get("STEWARD_HOME", "."))
handler = make_handler(_cfg, make_store(_cfg))
