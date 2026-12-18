"""Configuration from the environment and an optional .env file."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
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


@dataclass(frozen=True)
class Config:
    home: Path
    llm_provider: str = "mock"
    llm_model: str = "claude-haiku-5-5"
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
    database_url: str = field(default="", repr=False)
    store_path: Path | None = None
    dashboard_token: str = field(default="", repr=False)

    @classmethod
    def load(cls, home: str | Path | None = None) -> "Config":
        home_path = Path(home or os.environ.get("STEWARD_HOME", ".")).resolve()
        load_dotenv(home_path / ".env")
        e = os.environ.get
        store_path = e("STEWARD_STORE_PATH", "").strip()
        return cls(
            home=home_path,
            llm_provider=e("LLM_PROVIDER", "mock").strip().lower(),
            llm_model=e("LLM_MODEL", "claude-haiku-5-5"),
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
            database_url=e("STEWARD_DATABASE_URL", "").strip(),
            store_path=Path(store_path) if store_path else None,
            dashboard_token=e("STEWARD_DASHBOARD_TOKEN", "").strip(),
        )

    # --- sandbox layout -------------------------------------------------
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
