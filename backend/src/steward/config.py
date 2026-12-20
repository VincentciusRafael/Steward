"""Configuration from the environment and an optional .env file."""
from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path


def load_dotenv(path: Path) -> None:
    """Minimal .env loader. Variables already in the environment win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


def _bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes")


def _choice(getenv, name: str, default: str, allowed: tuple[str, ...]) -> str:
    """Read an enum-like env var, falling back to the default for unknown values."""
    value = getenv(name, default).strip().lower()
    return value if value in allowed else default


def _default_database_url(home: Path) -> str:
    explicit = (os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
                or os.environ.get("POSTGRES_PRISMA_URL")
                or os.environ.get("STEWARD_DATABASE_URL"))
    if explicit:
        return explicit
    return f"sqlite:///{(home / 'state' / 'steward.db').as_posix()}"


@dataclass(frozen=True)
class Config:
    home: Path
    llm_provider: str = "mock"
    llm_model: str = "claude-haiku-5-5"
    llm_fallback: str = ""             # comma list: provider[:model], tried in order
    anthropic_api_key: str = field(default="", repr=False)
    llm_timeout_sec: float = 20.0
    owner_name: str = "the mailbox owner"
    owner_address: str = "you@agentware.test"
    default_timezone: str = "UTC"
    max_steps: int = 8
    run_timeout_sec: float = 30.0
    max_replies_per_hour: int = 10
    max_bookings_per_day: int = 10
    allow_first_contact: bool = False
    poll_sec: float = 2.0
    price_in_per_mtok: float = 0.0
    price_out_per_mtok: float = 0.0
    store_path: Path | None = None
    dashboard_token: str = field(default="", repr=False)

    # --- dashboard / database / Vercel ------------------------------------
    database_url: str = field(default="sqlite:///./state/steward.db", repr=False)
    session_secret: str = field(default="", repr=False)
    cron_secret: str = field(default="", repr=False)
    ingest_secret: str = field(default="", repr=False)
    admin_email: str = ""
    admin_password: str = field(default="", repr=False)
    signup_mode: str = "closed"         # closed | open
    signup_role: str = "viewer"         # viewer | operator
    steward_env: str = "development"
    session_ttl_sec: int = 60 * 60 * 24 * 7
    cookie_secure: bool = False
    queue_mode: str = "local"           # local | vercel
    queue_topic: str = "steward-jobs"
    inline_jobs: bool = False
    workflows_enabled: bool = False
    blob_enabled: bool = False
    blob_access: str = "private"
    demo_seed: bool = True
    frontend_dist: str = ""
    mail_provider: str = "sandbox"
    calendar_provider: str = "sandbox"
    # --- external mail/calendar providers (OAuth) --------------------------
    google_client_id: str = ""
    google_client_secret: str = field(default="", repr=False)
    microsoft_client_id: str = ""
    microsoft_client_secret: str = field(default="", repr=False)
    microsoft_tenant: str = "common"
    public_url: str = ""              # e.g. https://steward.example.com (OAuth callback base)
    oauth_redirect_uri: str = ""       # optional explicit callback URL
    integration_account: str = ""     # mailbox address whose stored token is used
    token_encryption_key: str = field(default="", repr=False)

    @classmethod
    def load(cls, home: str | Path | None = None) -> "Config":
        raw_home = home or os.environ.get("STEWARD_HOME")
        if not raw_home:
            raw_home = "/tmp/steward" if os.environ.get("VERCEL") else "."
        home_path = Path(raw_home).resolve()
        load_dotenv(home_path / ".env")
        load_dotenv(home_path / ".env.local")
        e = os.environ.get
        on_vercel = bool(e("VERCEL"))
        steward_env = e("STEWARD_ENV", "production" if on_vercel else "development").strip().lower()
        queue_mode = e("QUEUE_MODE", "vercel" if on_vercel else "local").strip().lower()
        blob_access = e("BLOB_ACCESS", "private").strip().lower()
        store_path = e("STEWARD_STORE_PATH", "").strip()
        return cls(
            home=home_path,
            llm_provider=e("LLM_PROVIDER", "mock").strip().lower(),
            llm_model=e("LLM_MODEL", "claude-haiku-5-5"),
            llm_fallback=e("LLM_FALLBACK", ""),
            anthropic_api_key=e("ANTHROPIC_API_KEY", ""),
            llm_timeout_sec=float(e("LLM_TIMEOUT_SEC", "20")),
            owner_name=e("OWNER_NAME", "the mailbox owner"),
            owner_address=e("OWNER_ADDRESS", "you@agentware.test"),
            default_timezone=e("DEFAULT_TIMEZONE", "UTC"),
            max_steps=int(e("MAX_STEPS", "8")),
            run_timeout_sec=float(e("RUN_TIMEOUT_SEC", "30")),
            max_replies_per_hour=int(e("MAX_REPLIES_PER_HOUR", "10")),
            max_bookings_per_day=int(e("MAX_BOOKINGS_PER_DAY", "10")),
            allow_first_contact=_bool("ALLOW_FIRST_CONTACT", False),
            poll_sec=float(e("POLL_SEC", "2")),
            price_in_per_mtok=float(e("PRICE_IN_PER_MTOK", "0")),
            price_out_per_mtok=float(e("PRICE_OUT_PER_MTOK", "0")),
            database_url=_default_database_url(home_path),
            store_path=Path(store_path) if store_path else None,
            dashboard_token=e("STEWARD_DASHBOARD_TOKEN", "").strip(),
            session_secret=e("SESSION_SECRET", ""),
            cron_secret=e("CRON_SECRET", ""),
            ingest_secret=e("STEWARD_INGEST_SECRET", ""),
            admin_email=e("STEWARD_ADMIN_EMAIL", "").strip().lower(),
            admin_password=e("STEWARD_ADMIN_PASSWORD", ""),
            signup_mode=_choice(e, "STEWARD_SIGNUP_MODE", "closed", ("closed", "open")),
            signup_role=_choice(e, "STEWARD_SIGNUP_ROLE", "viewer", ("viewer", "operator")),
            steward_env=steward_env,
            session_ttl_sec=int(e("SESSION_TTL_SEC", str(60 * 60 * 24 * 7))),
            cookie_secure=_bool("COOKIE_SECURE", steward_env == "production"),
            queue_mode=queue_mode,
            queue_topic=e("STEWARD_QUEUE_TOPIC", "steward-jobs"),
            inline_jobs=_bool("STEWARD_INLINE_JOBS", queue_mode != "vercel"),
            workflows_enabled=_bool("WORKFLOWS_ENABLED", False),
            blob_enabled=_bool(
                "BLOB_ENABLED",
                bool(e("BLOB_READ_WRITE_TOKEN") or (on_vercel and e("BLOB_STORE_ID"))),
            ),
            blob_access=blob_access,
            demo_seed=_bool("STEWARD_DEMO_SEED", steward_env != "production"),
            frontend_dist=e("STEWARD_FRONTEND_DIST", ""),
            mail_provider=e("MAIL_PROVIDER", "sandbox").strip().lower(),
            calendar_provider=e("CALENDAR_PROVIDER", "sandbox").strip().lower(),
            google_client_id=e("GOOGLE_CLIENT_ID", "").strip(),
            google_client_secret=e("GOOGLE_CLIENT_SECRET", ""),
            microsoft_client_id=e("MICROSOFT_CLIENT_ID", "").strip(),
            microsoft_client_secret=e("MICROSOFT_CLIENT_SECRET", ""),
            microsoft_tenant=e("MICROSOFT_TENANT", "common").strip() or "common",
            public_url=e("STEWARD_PUBLIC_URL", "").strip().rstrip("/"),
            oauth_redirect_uri=e("OAUTH_REDIRECT_URI", "").strip(),
            integration_account=e("INTEGRATION_ACCOUNT", "").strip().lower(),
            token_encryption_key=e("STEWARD_TOKEN_ENCRYPTION_KEY", ""),
        )

    def with_overrides(self, **changes) -> "Config":
        """Return a copy with operational settings overridden (never mutates)."""
        allowed = {
            "llm_provider", "llm_model", "llm_timeout_sec", "owner_name", "owner_address",
            "default_timezone", "max_steps", "run_timeout_sec", "max_replies_per_hour",
            "max_bookings_per_day", "allow_first_contact", "poll_sec",
            "price_in_per_mtok", "price_out_per_mtok", "inline_jobs", "queue_mode",
            "workflows_enabled",
        }
        return replace(self, **{k: v for k, v in changes.items() if k in allowed})

    # --- sandbox layout -------------------------------------------------
    @property
    def signup_enabled(self) -> bool: return self.signup_mode == "open"
    @property
    def sandbox(self) -> Path: return self.home / "sandbox"
    @property
    def inbox(self) -> Path: return self.sandbox / "maildir" / "inbox"
    @property
    def processed(self) -> Path: return self.sandbox / "maildir" / "processed"
    @property
    def outbox(self) -> Path: return self.sandbox / "outbox"
    @property
    def review(self) -> Path: return self.sandbox / "review"
    @property
    def followups(self) -> Path: return self.sandbox / "followups"
    @property
    def digests(self) -> Path: return self.sandbox / "digests"
    @property
    def calendar_path(self) -> Path: return self.sandbox / "calendar.ics"
    @property
    def contacts_path(self) -> Path: return self.sandbox / "contacts.toml"
    @property
    def audit_path(self) -> Path: return self.home / "audit" / "audit.jsonl"
    @property
    def traces_dir(self) -> Path: return self.home / "traces"
    @property
    def state_dir(self) -> Path: return self.home / "state"
    @property
    def kill_file(self) -> Path: return self.home / "KILL"
    @property
    def local_db_path(self) -> Path: return self.home / "state" / "steward.db"
