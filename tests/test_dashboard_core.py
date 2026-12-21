"""Unit tests for dashboard config, database, audit chain, auth, queue and seeding."""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from api_helpers import (ADMIN_EMAIL, ADMIN_PASSWORD, ANTHROPIC_KEY, CRON_SECRET,
                         INGEST_SECRET, REF, SESSION_SECRET, make_config)

from steward import auth
from steward.audit import GENESIS, AuditLog, _hash
from steward.config import Config
from steward.db.audit_db import DatabaseAuditLog
from steward.db.engine import Database, database_kind, normalize_database_url, schema_status
from steward.db.models import AuditEvent, QueueJob, ReviewItem, utcnow
from steward.db.queue import (JobNotDue, STATUS_COMPLETED, STATUS_DEAD,
                              DatabaseJobQueue)
from steward.db.state_db import DatabaseState
from steward.runtime import (DEMO_ADMIN_EMAIL, DEMO_ADMIN_PASSWORD, Runtime,
                             reset_runtime, set_runtime)

CONFIG_ENV_KEYS = {
    "STEWARD_HOME", "VERCEL", "STEWARD_ENV", "LLM_PROVIDER", "LLM_MODEL",
    "ANTHROPIC_API_KEY", "LLM_TIMEOUT_SEC", "OWNER_NAME", "OWNER_ADDRESS",
    "DEFAULT_TIMEZONE", "MAX_STEPS", "RUN_TIMEOUT_SEC", "MAX_REPLIES_PER_HOUR",
    "MAX_BOOKINGS_PER_DAY", "ALLOW_FIRST_CONTACT", "POLL_SEC", "PRICE_IN_PER_MTOK",
    "PRICE_OUT_PER_MTOK", "DATABASE_URL", "POSTGRES_URL", "POSTGRES_PRISMA_URL",
    "SESSION_SECRET", "CRON_SECRET", "STEWARD_INGEST_SECRET", "STEWARD_ADMIN_EMAIL",
    "STEWARD_ADMIN_PASSWORD", "SESSION_TTL_SEC", "COOKIE_SECURE", "QUEUE_MODE",
    "STEWARD_QUEUE_TOPIC", "STEWARD_INLINE_JOBS", "WORKFLOWS_ENABLED", "BLOB_ENABLED",
    "BLOB_ACCESS", "BLOB_READ_WRITE_TOKEN", "BLOB_STORE_ID", "STEWARD_DEMO_SEED",
    "STEWARD_FRONTEND_DIST",
}


def clean_env(extra: dict | None = None) -> dict:
    base = {k: v for k, v in os.environ.items() if k not in CONFIG_ENV_KEYS}
    base.update(extra or {})
    return base


class ConfigTests(unittest.TestCase):
    def test_defaults_and_dotenv_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".env").write_text(
                "MAX_STEPS=12\nOWNER_NAME=From Dotenv\n"
                "# comment\nLLM_MODEL=claude-dotenv\n", encoding="utf-8")
            with mock.patch.dict(os.environ, clean_env(), clear=True):
                cfg = Config.load(home)
                self.assertEqual(cfg.max_steps, 12)
                self.assertEqual(cfg.owner_name, "From Dotenv")
                self.assertEqual(cfg.steward_env, "development")
                self.assertEqual(cfg.queue_mode, "local")
                self.assertTrue(cfg.inline_jobs)
                self.assertTrue(cfg.demo_seed)
                self.assertFalse(cfg.cookie_secure)
                self.assertEqual(cfg.llm_provider, "mock")
                self.assertEqual(cfg.database_url,
                                 f"sqlite:///{(home / 'state' / 'steward.db').as_posix()}")
            # Environment variables beat .env values (loaded with setdefault).
            env = clean_env({"MAX_STEPS": "5", "STEWARD_HOME": str(home)})
            with mock.patch.dict(os.environ, env, clear=True):
                cfg = Config.load()
                self.assertEqual(cfg.max_steps, 5)
                self.assertEqual(cfg.owner_name, "From Dotenv")

    def test_explicit_env_values(self):
        env = clean_env({
            "STEWARD_HOME": ".",
            "DATABASE_URL": "postgres://user:pass@db.example/steward",
            "LLM_PROVIDER": "anthropic",
            "LLM_MODEL": "claude-test",
            "ANTHROPIC_API_KEY": ANTHROPIC_KEY,
            "STEWARD_ADMIN_EMAIL": " Admin@Example.Test ",
            "STEWARD_ADMIN_PASSWORD": "secret-password-123",
            "SESSION_SECRET": SESSION_SECRET,
            "CRON_SECRET": CRON_SECRET,
            "STEWARD_INGEST_SECRET": INGEST_SECRET,
            "STEWARD_ENV": "production",
            "STEWARD_DEMO_SEED": "false",
            "QUEUE_MODE": "vercel",
            "WORKFLOWS_ENABLED": "true",
            "ALLOW_FIRST_CONTACT": "true",
            "BLOB_ENABLED": "1",
            "BLOB_ACCESS": "public",
            "STEWARD_INLINE_JOBS": "false",
            "SESSION_TTL_SEC": "3600",
        })
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, env, clear=True):
            cfg = Config.load(tmp)
        self.assertEqual(cfg.database_url, "postgres://user:pass@db.example/steward")
        self.assertEqual(cfg.llm_provider, "anthropic")
        self.assertEqual(cfg.llm_model, "claude-test")
        self.assertEqual(cfg.anthropic_api_key, ANTHROPIC_KEY)
        self.assertEqual(cfg.admin_email, "admin@example.test")
        self.assertEqual(cfg.admin_password, "secret-password-123")
        self.assertEqual(cfg.session_secret, SESSION_SECRET)
        self.assertEqual(cfg.cron_secret, CRON_SECRET)
        self.assertEqual(cfg.ingest_secret, INGEST_SECRET)
        self.assertEqual(cfg.steward_env, "production")
        self.assertTrue(cfg.cookie_secure)
        self.assertFalse(cfg.demo_seed)
        self.assertEqual(cfg.queue_mode, "vercel")
        self.assertTrue(cfg.workflows_enabled)
        self.assertTrue(cfg.allow_first_contact)
        self.assertTrue(cfg.blob_enabled)
        self.assertEqual(cfg.blob_access, "public")
        self.assertFalse(cfg.inline_jobs)
        self.assertEqual(cfg.session_ttl_sec, 3600)
        self.assertNotIn("secret-password-123", repr(cfg))
        self.assertNotIn(ANTHROPIC_KEY, repr(cfg))

    def test_vercel_defaults(self):
        env = clean_env({"VERCEL": "1", "STEWARD_HOME": ".",
                         "POSTGRES_URL": "postgresql://u:p@h:5432/db",
                         "BLOB_STORE_ID": "store_abc"})
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, env, clear=True):
            cfg = Config.load(tmp)
        self.assertEqual(cfg.steward_env, "production")
        self.assertTrue(cfg.cookie_secure)
        self.assertFalse(cfg.demo_seed)
        self.assertEqual(cfg.queue_mode, "vercel")
        self.assertFalse(cfg.inline_jobs)
        self.assertTrue(cfg.blob_enabled)
        self.assertEqual(cfg.blob_access, "private")
        self.assertEqual(cfg.database_url, "postgresql://u:p@h:5432/db")
        self.assertEqual(cfg.queue_topic, "steward-jobs")

    def test_with_overrides_is_allowlisted_and_immutable(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(Path(tmp))
            changed = cfg.with_overrides(owner_name="Ada", max_steps=12,
                                         database_url="sqlite:///evil.db")
            self.assertEqual(changed.owner_name, "Ada")
            self.assertEqual(changed.max_steps, 12)
            self.assertEqual(changed.database_url, cfg.database_url)
            self.assertEqual(cfg.owner_name, "the mailbox owner")


class DatabaseAndAuditTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db = Database(f"sqlite:///{(Path(self._tmp.name) / 'core.db').as_posix()}")
        self.addCleanup(self.db.dispose)

    def test_url_normalization_and_database_kind(self):
        self.assertEqual(normalize_database_url("postgres://u:p@h/db"),
                         "postgresql+psycopg://u:p@h/db")
        self.assertEqual(normalize_database_url("postgresql://u:p@h/db"),
                         "postgresql+psycopg://u:p@h/db")
        self.assertEqual(normalize_database_url("sqlite:///x.db"), "sqlite:///x.db")
        self.assertTrue(self.db.is_sqlite)
        self.assertEqual(database_kind(self.db), "sqlite")

    def test_audit_chain_redaction_and_tamper_detection(self):
        secret = "super-secret-value-12345"
        audit = DatabaseAuditLog(self.db, {secret})
        first = audit.append("run-1", "run_start", {
            "file": "a.eml", "api_key": secret, "nested": [f"Bearer {secret}"],
        })
        self.assertEqual(first["seq"], 1)
        self.assertEqual(first["prev"], GENESIS)
        self.assertEqual(first["hash"], _hash(first))
        self.assertNotIn(secret, str(first["data"]))
        self.assertIn("[REDACTED:secret]", str(first["data"]))
        second = audit.append("run-1", "run_end", {"outcome": "booked"})
        self.assertEqual(second["seq"], 2)
        self.assertEqual(second["prev"], first["hash"])
        self.assertEqual(audit.verify(), (True, None, 2))

        # A fresh instance continues from the persisted chain head.
        resumed = DatabaseAuditLog(self.db)
        third = resumed.append("run-2", "run_start", {"file": "b.eml"})
        self.assertEqual(third["seq"], 3)
        self.assertEqual(third["prev"], second["hash"])
        self.assertEqual(resumed.verify(), (True, None, 3))
        self.assertEqual(len(resumed.events("run-1")), 2)

        # Tampering with stored data breaks verification at that row.
        with self.db.write_lock, self.db.session() as s:
            row = s.get(AuditEvent, 2)
            row.data = {**(row.data or {}), "outcome": "tampered"}
        self.assertEqual(resumed.verify(), (False, 2, 2))

    def test_additive_schema_drift_is_repaired_without_data_loss(self):
        with self.db.write_lock, self.db.session() as s:
            s.add(ReviewItem(id="r1", run_id="run-1", message_id="m1", file="a.eml",
                             reason="needs review", status="pending", created_at=utcnow()))
        self.assertTrue(schema_status(self.db)["current"])

        # Simulate a database provisioned before ReviewItem.draft existed.
        from sqlalchemy import text
        with self.db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE review_items DROP COLUMN draft"))
        self.assertFalse(schema_status(self.db)["current"])
        self.assertEqual(self.db.missing_schema()["missing_columns"],
                         {"review_items": ["draft"]})

        repair = self.db.sync_schema()
        self.assertIn("review_items.draft", repair["added"])
        self.assertTrue(schema_status(self.db)["current"])
        with self.db.session() as s:
            row = s.get(ReviewItem, "r1")
            self.assertEqual(row.reason, "needs review")   # existing data preserved
            self.assertIsNone(row.draft)

    def test_import_records_from_legacy_file_log(self):
        legacy_path = Path(self._tmp.name) / "audit.jsonl"
        legacy = AuditLog(legacy_path)
        legacy.append("r1", "run_start", {"file": "a.eml"})
        legacy.append("r1", "run_end", {"outcome": "booked"})
        db_audit = DatabaseAuditLog(self.db)
        self.assertEqual(db_audit.import_records(legacy.events()), 2)
        self.assertEqual(db_audit.verify(), (True, None, 2))
        # Importing again into a non-empty chain is a no-op.
        self.assertEqual(db_audit.import_records(legacy.events()), 0)
        nxt = db_audit.append("r2", "run_start", {})
        self.assertEqual(nxt["seq"], 3)
        self.assertEqual(db_audit.verify(), (True, None, 3))
        broken = legacy.events()
        broken[1]["data"]["outcome"] = "changed"
        with self.assertRaises(ValueError):
            DatabaseAuditLog(Database("sqlite:///:memory:")).import_records(broken)


class AuthUnitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db = Database(f"sqlite:///{(Path(self._tmp.name) / 'auth.db').as_posix()}")
        self.addCleanup(self.db.dispose)

    def test_password_hashing_and_tokens(self):
        self.assertTrue(auth.hash_password("long-enough-pw").startswith("pbkdf2_sha256$260000$"))
        with self.assertRaises(ValueError):
            auth.hash_password("short")
        stored = auth.hash_password("long-enough-pw")
        self.assertTrue(auth.verify_password("long-enough-pw", stored))
        self.assertFalse(auth.verify_password("wrong-password", stored))
        self.assertFalse(auth.verify_password("long-enough-pw", "garbage"))

        user = auth.create_user(self.db, "Owner@Example.test", "long-enough-pw", role="admin")
        self.assertEqual(user.email, "owner@example.test")
        token = auth.create_session_token(user, SESSION_SECRET, 300)
        payload = auth.verify_session_token(token, SESSION_SECRET)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["sub"], user.id)
        self.assertEqual(payload["pv"], auth.password_version(user))
        # Wrong secret, tampered signature and expired tokens are rejected.
        self.assertIsNone(auth.verify_session_token(token, "other-secret"))
        self.assertIsNone(auth.verify_session_token(
            token[:-1] + ("0" if token[-1] != "0" else "1"), SESSION_SECRET))
        self.assertIsNone(auth.verify_session_token(
            auth.create_session_token(user, SESSION_SECRET, -10), SESSION_SECRET))
        # A password change changes the fingerprint, revoking old tokens.
        old_pv = payload["pv"]
        updated = auth.update_user(self.db, user.id, {"password": "another-long-pw"})
        self.assertNotEqual(old_pv, auth.password_version(updated))

    def test_user_rules(self):
        self.assertIsNone(auth.authenticate(self.db, "missing@example.test", "whatever-pw"))
        admin = auth.create_user(self.db, "admin@example.test", "admin-password-1", role="admin")
        with self.assertRaises(auth.UserExistsError):
            auth.create_user(self.db, "ADMIN@example.test", "admin-password-1")
        with self.assertRaises(auth.UserRuleError):
            auth.create_user(self.db, "not-an-email", "admin-password-1")
        with self.assertRaises(auth.UserRuleError):
            auth.create_user(self.db, "short@example.test", "short")
        with self.assertRaises(auth.UserRuleError):
            auth.update_user(self.db, admin.id, {"role": "viewer"})
        with self.assertRaises(auth.UserRuleError):
            auth.update_user(self.db, admin.id, {"active": False})
        second = auth.create_user(self.db, "second@example.test", "second-password", role="admin")
        demoted = auth.update_user(self.db, admin.id, {"role": "operator"})
        self.assertEqual(demoted.role, "operator")
        with self.assertRaises(auth.UserRuleError):
            auth.update_user(self.db, second.id, {"active": False})

    def test_session_secret_generated_and_persisted(self):
        home = Path(self._tmp.name) / "secrets"
        home.mkdir()
        cfg = make_config(home, session_secret="")
        db = Database(cfg.database_url)
        self.addCleanup(db.dispose)
        generated = auth.resolve_session_secret(cfg, db)
        self.assertGreaterEqual(len(generated), 32)
        self.assertEqual(auth.resolve_session_secret(cfg, db), generated)
        cfg2 = make_config(home)
        configured = auth.resolve_session_secret(cfg2, db)
        self.assertEqual(configured, SESSION_SECRET)
        # Generated secrets are stored in the DB, not in env or files.
        self.assertNotEqual(generated, SESSION_SECRET)

    def test_database_state_claims(self):
        state = DatabaseState(self.db)
        self.assertFalse(state.seen("<m1@example.test>"))
        self.assertTrue(state.claim("<m1@example.test>", "run-a"))
        self.assertFalse(state.claim("<m1@example.test>", "run-b"))
        self.assertFalse(state.seen("<m1@example.test>"))
        state.release("<m1@example.test>", "run-a")
        self.assertTrue(state.claim("<m1@example.test>", "run-b"))
        state.mark("<m1@example.test>", "held")
        self.assertTrue(state.seen("<m1@example.test>"))
        self.assertEqual(state.outcome("<m1@example.test>"), "held")
        state.forget("<m1@example.test>")
        self.assertFalse(state.seen("<m1@example.test>"))


class QueueUnitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db = Database(f"sqlite:///{(Path(self._tmp.name) / 'queue.db').as_posix()}")
        self.addCleanup(self.db.dispose)
        self.queue = DatabaseJobQueue(self.db, backoff_base_sec=30.0)

    def test_idempotent_enqueue_and_listing(self):
        first = self.queue.enqueue("process_email", {"inbound_id": "a"}, idempotency_key="k1")
        again = self.queue.enqueue("process_email", {"inbound_id": "b"}, idempotency_key="k1")
        self.assertEqual(first["id"], again["id"])
        self.assertEqual(again["payload"], {"inbound_id": "a"})
        self.assertEqual(again["attempts"], 0)
        second = self.queue.enqueue("process_email", {"inbound_id": "c"}, idempotency_key="k2")
        self.assertNotEqual(first["id"], second["id"])
        unrelated = self.queue.enqueue("process_email", {"inbound_id": "d"},
                                       idempotency_key=None)
        self.assertEqual(len({first["id"], second["id"], unrelated["id"]}), 3)
        listing = self.queue.list(limit=2, offset=0)
        self.assertEqual(listing["total"], 3)
        self.assertEqual(len(listing["items"]), 2)
        self.assertEqual(self.queue.list(status="completed")["total"], 0)
        self.assertIsNone(self.queue.get("missing"))

    def test_claim_due_and_not_due(self):
        delayed = self.queue.enqueue("process_email", {}, idempotency_key="delayed",
                                     delay_seconds=60)
        self.assertIsNone(self.queue.claim_next())
        with self.assertRaises(JobNotDue):
            self.queue.claim(delayed["id"])
        ready = self.queue.enqueue("process_email", {"inbound_id": "x"},
                                   idempotency_key="ready")
        claimed = self.queue.claim_next()
        self.assertEqual(claimed["id"], ready["id"])
        self.assertEqual(claimed["status"], "running")
        self.assertEqual(claimed["attempts"], 1)
        # A running job is not claimable again; another worker gets "retry later".
        with self.assertRaises(JobNotDue):
            self.queue.claim(ready["id"])
        self.queue.complete(ready["id"], {"ok": True})
        done = self.queue.get(ready["id"])
        self.assertEqual(done["status"], STATUS_COMPLETED)
        self.assertEqual(done["result"], {"ok": True})
        self.assertIsNone(self.queue.claim(ready["id"]))
        self.assertIsNone(self.queue.claim("no-such-job"))
        self.assertIsNone(self.queue.claim_next())

    def test_defer_returns_job_without_consuming_attempt(self):
        job = self.queue.enqueue("process_email", {"inbound_id": "x"}, idempotency_key="defer")
        claimed = self.queue.claim(job["id"])
        self.assertEqual(claimed["attempts"], 1)
        deferred = self.queue.defer(job["id"], 15.0)
        self.assertEqual(deferred["status"], "pending")
        self.assertEqual(deferred["attempts"], 0)
        self.assertIsNone(deferred["started_at"])
        self.assertGreater(deferred["run_after"], datetime.now(timezone.utc).isoformat())
        with self.assertRaises(JobNotDue):
            self.queue.claim(job["id"])
        self.assertEqual(self.queue.make_due_now(), 1)
        self.assertIsNotNone(self.queue.claim(job["id"]))

    def test_retry_backoff_dead_letter_and_manual_retry(self):
        job = self.queue.enqueue("process_email", {}, idempotency_key="retry", max_attempts=3)
        claimed = self.queue.claim_next()
        first_fail = self.queue.fail(claimed["id"], "boom 1", retry=True)
        self.assertEqual(first_fail["status"], "pending")
        self.assertEqual(first_fail["attempts"], 1)
        delay = (datetime.fromisoformat(first_fail["run_after"])
                 - datetime.now(timezone.utc)).total_seconds()
        self.assertGreater(delay, 20)
        self.assertLessEqual(delay, 31)
        self.assertIsNone(self.queue.claim_next())      # still backing off

        self.queue.make_due_now()
        second = self.queue.claim_next()
        self.assertEqual(second["attempts"], 2)
        failed = self.queue.fail(second["id"], "boom 2", retry=True)
        self.assertEqual(failed["status"], "pending")
        self.queue.make_due_now()
        third = self.queue.claim_next()
        self.assertEqual(third["attempts"], 3)
        dead = self.queue.fail(third["id"], "boom 3", retry=True)
        self.assertEqual(dead["status"], STATUS_DEAD)
        self.assertEqual(dead["last_error"], "boom 3")
        self.assertEqual(self.queue.stats()["dead"], 1)
        self.assertIsNone(self.queue.claim(dead["id"]))

        reset = self.queue.retry(job["id"])
        self.assertEqual(reset["status"], "pending")
        self.assertEqual(reset["attempts"], 0)
        self.assertIsNone(reset["last_error"])
        self.assertIsNotNone(self.queue.claim_next())

    def test_permanent_failure_and_stale_lease_recovery(self):
        job = self.queue.enqueue("process_email", {}, idempotency_key="perm", max_attempts=2)
        claimed = self.queue.claim(job["id"])
        dead = self.queue.fail(claimed["id"], "permanent", retry=False)
        self.assertEqual(dead["status"], STATUS_DEAD)

        job2 = self.queue.enqueue("process_email", {}, idempotency_key="stale", max_attempts=2)
        first = self.queue.claim_next()
        self.assertEqual(first["id"], job2["id"])
        old = datetime.now(timezone.utc) - timedelta(hours=2)
        with self.db.write_lock, self.db.session() as s:
            row = s.get(QueueJob, job2["id"])
            row.started_at = old
        recovered = self.queue.claim_next()
        self.assertEqual(recovered["id"], job2["id"])
        self.assertEqual(recovered["attempts"], 2)
        with self.db.write_lock, self.db.session() as s:
            row = s.get(QueueJob, job2["id"])
            row.started_at = old
        self.assertIsNone(self.queue.claim_next())
        final = self.queue.get(job2["id"])
        self.assertEqual(final["status"], STATUS_DEAD)
        self.assertIn("lease expired", final["last_error"])

    def test_publish_tracking(self):
        job = self.queue.enqueue("process_email", {}, idempotency_key="pub")
        pending = self.queue.pending_unpublished()
        self.assertEqual([j["id"] for j in pending], [job["id"]])
        self.queue.mark_published(job["id"], "remote-1")
        stored = self.queue.get(job["id"])
        self.assertEqual(stored["remote_id"], "remote-1")
        self.assertIsNotNone(stored["published_at"])
        self.assertEqual(self.queue.pending_unpublished(), [])


class RuntimeBootstrapTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)

    def _runtime(self, home: Path | None = None, **overrides) -> Runtime:
        cfg = make_config(home or self.home, **overrides)
        rt = Runtime(cfg, clock=lambda: REF, seed_demo=cfg.demo_seed)
        self.addCleanup(rt.close)         # LIFO: close DB before removing the temp dir
        return rt

    def test_production_without_admin_creates_no_users_and_no_demo(self):
        rt = self._runtime(steward_env="production", cookie_secure=True,
                           admin_email="", admin_password="")
        rt.bootstrap()
        self.assertFalse(rt.demo_admin)
        self.assertEqual(auth.count_users(rt.db), 0)
        self.assertEqual(rt.audit.verify(), (True, None, 0))

    def test_explicit_admin_and_bootstrap_is_idempotent(self):
        rt = self._runtime()
        rt.bootstrap()
        rt.bootstrap()
        self.assertFalse(rt.demo_admin)
        users = auth.list_users(rt.db)
        self.assertEqual(len(users), 1)
        self.assertEqual(users[0].email, ADMIN_EMAIL)
        self.assertEqual(users[0].role, "admin")
        self.assertTrue(auth.verify_password(ADMIN_PASSWORD, users[0].password_hash))
        self.assertEqual(rt.audit.verify(), (True, None, 0))

    def test_runtime_secrets_are_redacted_from_audit(self):
        rt = self._runtime(anthropic_api_key=ANTHROPIC_KEY)
        for secret in (ADMIN_PASSWORD, SESSION_SECRET, CRON_SECRET, INGEST_SECRET,
                       ANTHROPIC_KEY):
            self.assertIn(secret, rt.secret_values)
        rec = rt.audit.append("r", "control", {
            "by": ADMIN_PASSWORD, "note": f"key {ANTHROPIC_KEY}",
            "session": SESSION_SECRET,
        })
        text = str(rec["data"])
        for secret in (ADMIN_PASSWORD, SESSION_SECRET, ANTHROPIC_KEY):
            self.assertNotIn(secret, text)
        self.assertTrue(rt.audit.verify()[0])

    def test_demo_admin_and_seeded_workspace(self):
        from sqlalchemy import func, select

        from steward.db.models import (AgentRun, CalendarEvent, Contact, InboundMessage,
                                       OutboxMessage, ReviewItem)
        rt = self._runtime(admin_email="", admin_password="", demo_seed=True)
        rt.bootstrap()
        self.assertTrue(rt.demo_admin)
        admin = auth.get_user_by_email(rt.db, DEMO_ADMIN_EMAIL)
        self.assertIsNotNone(admin)
        self.assertEqual(admin.role, "admin")
        self.assertTrue(auth.verify_password(DEMO_ADMIN_PASSWORD, admin.password_hash))
        self.assertIn(SESSION_SECRET, rt.secret_values)

        with rt.db.session() as s:
            self.assertEqual(int(s.scalar(select(func.count()).select_from(Contact))), 3)
            self.assertEqual(int(s.scalar(select(func.count()).select_from(AgentRun))), 4)
            self.assertEqual(int(s.scalar(select(func.count()).select_from(OutboxMessage))), 1)
            self.assertEqual(int(s.scalar(select(func.count()).select_from(CalendarEvent))), 2)
            self.assertEqual(int(s.scalar(select(func.count()).select_from(QueueJob))), 0)
            outcomes = {str(k): int(v) for k, v in s.execute(
                select(AgentRun.outcome, func.count()).group_by(AgentRun.outcome)
            ).all()}
            self.assertEqual(outcomes, {"booked": 1, "filed": 1, "held": 2})
            statuses = {str(k): int(v) for k, v in s.execute(
                select(InboundMessage.status, func.count())
                .group_by(InboundMessage.status)
            ).all()}
            self.assertEqual(statuses, {"processed": 2, "held": 2})
            reviews = s.scalars(select(ReviewItem)).all()
            self.assertEqual(len(reviews), 2)
            self.assertTrue(all(r.status == "pending" for r in reviews))
            reasons = " | ".join(r.reason for r in reviews)
            self.assertIn("first-time sender", reasons)
            self.assertIn("credential_request", reasons)
        self.assertEqual(rt.audit.verify(), (True, None, 57))

    def test_runtime_registry_reset(self):
        rt = self._runtime()
        set_runtime(rt)
        reset_runtime()
        # reset_runtime closes the runtime; a second reset is harmless.
        reset_runtime()

    def test_unavailable_llm_fails_safe(self):
        from api_helpers import eml

        rt = self._runtime(llm_provider="anthropic", anthropic_api_key="",
                           admin_email="", admin_password="", demo_seed=False)
        rt.bootstrap()
        from steward import agent_service
        res = agent_service.ingest_raw(
            rt, eml(mid="<llm@example.test>").encode(), "llm.eml", process_now=True)
        run = res["result"]
        self.assertEqual(run.outcome, "held")
        self.assertIn("unavailable", run.reason)


if __name__ == "__main__":   # pragma: no cover
    unittest.main()
