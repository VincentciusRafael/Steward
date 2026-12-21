"""Runtime wiring: one container for config, database, audit, queue and agent runner.

The FastAPI app, background workers and the CLI all build on `Runtime`, so the
dashboard and the queue act on the same database-backed state. The legacy file-based
CLI/dashboard keeps using `Config` + `Runner` directly and is untouched.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

from .auth import count_users, create_user, resolve_session_secret
from .blob import BlobStorage
from .config import Config
from .db.audit_db import DatabaseAuditLog
from .db.engine import Database
from .db.killswitch_db import DatabaseKillSwitch
from .db.queue import DatabaseJobQueue
from .db.state_db import DatabaseState
from .db.toolbox_db import DatabaseToolbox
from .db.models import AgentRun, CalendarEvent, Contact, InboundMessage
from .llm import LLMError, make_llm
from .run_recorder import DatabaseRunRecorder
from .runner import Runner
from .security import known_secret_values
from .sender_check import Contact as SenderContact, Contacts
from .settings_service import effective_config

log = logging.getLogger("steward.runtime")

DEMO_ADMIN_EMAIL = "admin@steward.local"
DEMO_ADMIN_PASSWORD = "steward-demo"


class UnavailableLLM:
    """Placeholder LLM so a misconfigured provider fails safe (message held) instead of
    crashing the whole API or worker."""

    def __init__(self, provider: str, model: str, reason: str) -> None:
        self.name = provider or "unknown"
        self.model = model or ""
        self.reason = reason

    def extract(self, req):  # noqa: ARG002
        raise LLMError(f"LLM provider {self.name!r} is unavailable: {self.reason}")


class Runtime:
    def __init__(self, cfg: Config, *, db: Database | None = None, blob: BlobStorage | None = None,
                 queue: DatabaseJobQueue | None = None, audit: DatabaseAuditLog | None = None,
                 kill: DatabaseKillSwitch | None = None, seed_demo: bool | None = None,
                 clock=None, llm=None) -> None:
        self.cfg = cfg
        self.db = db or Database(cfg.database_url)
        self.blob = blob if blob is not None else BlobStorage(cfg)
        self.queue = queue if queue is not None else DatabaseJobQueue(self.db)
        self._seed_demo = cfg.demo_seed if seed_demo is None else bool(seed_demo)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._llm_override = llm
        self._bootstrapped = False
        self._bootstrap_lock = threading.Lock()
        self._integrations = None
        self._integrations_lock = threading.Lock()
        self.demo_admin = False
        # Resolving this early keeps a stable signing secret across serverless instances,
        # and adds it to the redaction set so it can never leak into audit data.
        self.session_secret = resolve_session_secret(cfg, self.db)
        if cfg.steward_env == "production" and not cfg.session_secret:
            log.warning("SESSION_SECRET is not set: a generated signing secret is stored in "
                        "the database. Set SESSION_SECRET in production so every instance "
                        "shares it and a database leak cannot forge sessions.")
        if cfg.steward_env == "production" and cfg.demo_seed:
            log.warning("STEWARD_DEMO_SEED is enabled in production; demo data will be "
                        "seeded into an empty workspace.")
        secrets = {v for v in (
            cfg.anthropic_api_key, cfg.session_secret, cfg.cron_secret, cfg.ingest_secret,
            cfg.admin_password, self.session_secret, cfg.google_client_secret,
            cfg.microsoft_client_secret, cfg.token_encryption_key,
        ) if v and len(v) >= 8}
        secrets |= known_secret_values(cfg.home)
        self.secret_values: frozenset[str] = frozenset(secrets)
        self.audit = audit if audit is not None else DatabaseAuditLog(self.db, self.secret_values)
        self.kill = kill if kill is not None else DatabaseKillSwitch(self.db)

    # ------------------------------------------------------------------
    def now(self) -> datetime:
        return self._clock()

    def effective_cfg(self) -> Config:
        return effective_config(self.cfg, self.db)

    @property
    def inline_processing(self) -> bool:
        return self.cfg.queue_mode != "vercel" and bool(self.cfg.inline_jobs)

    # ------------------------------------------------------------------
    def load_contacts(self) -> Contacts:
        from sqlalchemy import select
        with self.db.session() as s:
            rows = s.scalars(select(Contact).order_by(Contact.name, Contact.email)).all()
            return Contacts(tuple(SenderContact(r.name, r.email, r.title or "") for r in rows))

    def _make_llm(self, cfg: Config):
        if self._llm_override is not None:
            return self._llm_override
        try:
            return make_llm(cfg)
        except LLMError as e:
            log.warning("LLM unavailable, runs will fail safe: %s", e)
            return UnavailableLLM(cfg.llm_provider, cfg.llm_model, str(e))

    def integrations(self):
        """Mail/calendar adapters for this runtime (built once, safe to share)."""
        if self._integrations is None:
            with self._integrations_lock:
                if self._integrations is None:
                    from .integrations.factory import build_integrations
                    self._integrations = build_integrations(
                        self.cfg, self.db,
                        key_material=self.cfg.token_encryption_key or self.session_secret)
        return self._integrations

    def token_key_material(self) -> str:
        """Key used to encrypt OAuth tokens at rest (never exposed by the API)."""
        return (self.cfg.token_encryption_key or self.session_secret or "").strip()

    def make_runner(self, cfg: Config | None = None) -> Runner:
        eff = cfg or self.effective_cfg()
        return Runner(
            eff,
            llm=self._make_llm(eff),
            kill=self.kill,
            now=self._clock,
            audit=self.audit,
            state=DatabaseState(self.db),
            toolbox=DatabaseToolbox(eff, self.db, self.blob,
                                    integrations=self.integrations()),
            recorder=DatabaseRunRecorder(self.db),
            write_trace_files=False,
            secrets=self.secret_values,
            contacts_loader=self.load_contacts,
        )

    # ------------------------------------------------------------------
    def _db_is_empty(self) -> bool:
        from sqlalchemy import func, select
        with self.db.session() as s:
            for model in (InboundMessage, AgentRun, CalendarEvent, Contact):
                if int(s.scalar(select(func.count()).select_from(model)) or 0) > 0:
                    return False
        return True

    def bootstrap(self) -> "Runtime":
        """Create the first admin user and (outside production) demo data. Idempotent."""
        if self._bootstrapped:
            return self
        with self._bootstrap_lock:
            if self._bootstrapped:
                return self
            if count_users(self.db) == 0:
                email = (self.cfg.admin_email or "").strip().lower()
                password = self.cfg.admin_password or ""
                if email and password:
                    try:
                        create_user(self.db, email, password, name="Administrator", role="admin")
                    except ValueError as e:
                        log.warning("could not create bootstrap admin: %s", e)
                elif self.cfg.steward_env != "production":
                    try:
                        create_user(self.db, DEMO_ADMIN_EMAIL, DEMO_ADMIN_PASSWORD,
                                    name="Demo Admin", role="admin")
                        self.demo_admin = True
                    except ValueError:
                        pass
                else:
                    log.warning("No dashboard users exist. Set STEWARD_ADMIN_EMAIL and "
                                "STEWARD_ADMIN_PASSWORD to bootstrap an admin account.")
            if self._seed_demo and self._db_is_empty():
                try:
                    from .seed_db import seed_demo
                    seed_demo(self)
                except Exception:  # noqa: BLE001 - demo data must never block startup
                    log.exception("demo seed failed")
            self._bootstrapped = True
        return self

    def close(self) -> None:
        self.db.dispose()


_runtime: Runtime | None = None
_runtime_lock = threading.Lock()


def get_runtime() -> Runtime:
    """Process-wide runtime built from the environment (lazy: no DB touch at import)."""
    global _runtime
    if _runtime is None:
        with _runtime_lock:
            if _runtime is None:
                rt = Runtime(Config.load())
                rt.bootstrap()
                _runtime = rt
    return _runtime


def set_runtime(runtime: Runtime | None) -> None:
    global _runtime
    _runtime = runtime


def reset_runtime() -> None:
    global _runtime
    with _runtime_lock:
        rt, _runtime = _runtime, None
    if rt is not None:
        rt.close()
