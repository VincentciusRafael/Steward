"""Shared fixtures for dashboard API, runtime, queue and seed tests."""
from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "backend" / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from fastapi.testclient import TestClient  # noqa: E402
from steward.api import routes_auth  # noqa: E402
from steward.api.app import create_app  # noqa: E402
from steward.config import Config  # noqa: E402
from steward.runtime import Runtime  # noqa: E402

from helpers import eml  # noqa: E402,F401 (re-exported for API tests)

REF = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)   # Friday
ADMIN_EMAIL = "admin@example.test"
ADMIN_PASSWORD = "admin-password-1"
OPERATOR_EMAIL = "operator@example.test"
OPERATOR_PASSWORD = "operator-password-1"
VIEWER_EMAIL = "viewer@example.test"
VIEWER_PASSWORD = "viewer-password-1"
SESSION_SECRET = "test-session-secret-0123456789abcdef"
CRON_SECRET = "test-cron-secret-0123456789"
INGEST_SECRET = "test-ingest-secret-0123456789"
ANTHROPIC_KEY = "sk-ant-test-NOT-REAL-0123456789"
CSRF_HEADER = "X-Steward-CSRF"


def make_config(home: Path, **overrides) -> Config:
    """A completely isolated config: SQLite under the temp home, explicit admin/secrets."""
    base = Config(
        home=home,
        database_url=f"sqlite:///{(home / 'steward-test.db').as_posix()}",
        session_secret=SESSION_SECRET,
        cron_secret=CRON_SECRET,
        ingest_secret=INGEST_SECRET,
        admin_email=ADMIN_EMAIL,
        admin_password=ADMIN_PASSWORD,
        demo_seed=False,
        inline_jobs=True,
        anthropic_api_key="",
    )
    return replace(base, **overrides) if overrides else base


class ApiCase(unittest.TestCase):
    """One runtime + FastAPI app per test with an admin cookie client."""

    cfg_overrides: dict = {}
    seed_demo = False
    bootstrap_admin = True

    def setUp(self) -> None:
        routes_auth._failures.clear()
        self.addCleanup(routes_auth._failures.clear)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        overrides = dict(self.cfg_overrides)
        if not self.bootstrap_admin:
            overrides.setdefault("admin_email", "")
            overrides.setdefault("admin_password", "")
        self.cfg = make_config(self.home, **overrides)
        self.rt = Runtime(self.cfg, clock=lambda: REF, seed_demo=self.seed_demo)
        self.addCleanup(self.rt.close)
        self.rt.bootstrap()
        self.app = create_app(self.rt)
        self.client = self.new_client()
        if self.bootstrap_admin:
            self.login(self.client)

    def new_client(self) -> TestClient:
        client = TestClient(self.app)
        self.addCleanup(client.close)
        return client

    def login(self, client: TestClient, email: str = ADMIN_EMAIL,
              password: str = ADMIN_PASSWORD, *, expect: int = 200):
        resp = client.post("/api/auth/login", json={"email": email, "password": password},
                           headers={CSRF_HEADER: "1"})
        self.assertEqual(resp.status_code, expect, resp.text)
        return resp

    def client_for(self, email: str, password: str) -> TestClient:
        client = self.new_client()
        self.login(client, email, password)
        return client

    def add_contact(self, email: str, name: str = "Mila Vantongeren", title: str = "") -> None:
        import uuid

        from steward.db.models import Contact
        with self.rt.db.write_lock, self.rt.db.session() as s:
            s.add(Contact(id=uuid.uuid4().hex[:16], name=name, email=email.lower(),
                          title=title, created_at=REF))

    def create_user(self, email: str, password: str, role: str = "operator",
                    name: str | None = None) -> dict:
        body: dict = {"email": email, "password": password, "role": role}
        if name:
            body["name"] = name
        resp = self.post("/api/users", json=body)
        self.assertEqual(resp.status_code, 201, resp.text)
        return resp.json()

    # -- request helpers (mutations carry the CSRF header by default) --------
    @staticmethod
    def _headers(csrf: bool, extra: dict | None) -> dict:
        headers = dict(extra or {})
        if csrf:
            headers.setdefault(CSRF_HEADER, "1")
        return headers

    def get(self, path: str, client: TestClient | None = None, **kw):
        return (client or self.client).get(path, **kw)

    def post(self, path: str, client: TestClient | None = None, *, csrf: bool = True, **kw):
        kw["headers"] = self._headers(csrf, kw.get("headers"))
        return (client or self.client).post(path, **kw)

    def put(self, path: str, client: TestClient | None = None, *, csrf: bool = True, **kw):
        kw["headers"] = self._headers(csrf, kw.get("headers"))
        return (client or self.client).put(path, **kw)

    def patch(self, path: str, client: TestClient | None = None, *, csrf: bool = True, **kw):
        kw["headers"] = self._headers(csrf, kw.get("headers"))
        return (client or self.client).patch(path, **kw)

    def delete(self, path: str, client: TestClient | None = None, *, csrf: bool = True, **kw):
        kw["headers"] = self._headers(csrf, kw.get("headers"))
        return (client or self.client).delete(path, **kw)
