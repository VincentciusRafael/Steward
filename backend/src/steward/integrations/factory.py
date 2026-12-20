"""Select integration adapters from configuration.

Sandbox adapters keep the local Maildir/outbox and Steward's own calendar.
Gmail, Microsoft Graph mail and Google/Microsoft calendars are selected by
name and authenticate with OAuth credentials stored in the database. An
unknown provider is an explicit error, never a silent fallback to sandbox.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..config import Config
from ..db.engine import Database
from .gmail import GmailMailSender, GmailMailSource
from .google_calendar import GoogleCalendar
from .graph import GraphCalendar, GraphMailSender, GraphMailSource
from .oauth_store import get_credential
from .ports import CalendarProvider, MailSender, MailSource, ProviderError
from .sandbox import SandboxCalendar, SandboxMailSender, SandboxMailSource

MAIL_ALIASES = {
    "sandbox": "sandbox", "gmail": "gmail", "google": "gmail",
    "microsoft": "microsoft", "outlook": "microsoft", "graph": "microsoft",
}
CALENDAR_ALIASES = {
    "sandbox": "sandbox", "google": "google", "google_calendar": "google",
    "google-calendar": "google", "microsoft": "microsoft", "outlook": "microsoft",
    "graph": "microsoft",
}
SUPPORTED = {"mail": {"sandbox", "gmail", "microsoft"},
             "calendar": {"sandbox", "google", "microsoft"}}

MAIL_PROVIDER_FOR_ADAPTER = {"gmail": "google", "microsoft": "microsoft"}
CALENDAR_PROVIDER_FOR_ADAPTER = {"google": "google", "microsoft": "microsoft"}


@dataclass(frozen=True)
class Integrations:
    mail_source: MailSource
    mail_sender: MailSender
    calendar: CalendarProvider
    providers: dict

    @property
    def mail_provider(self) -> str:
        return str(self.providers.get("mail") or "sandbox")

    @property
    def calendar_provider(self) -> str:
        return str(self.providers.get("calendar") or "sandbox")

    def summary(self) -> dict:
        return {
            "mail": self.mail_provider,
            "calendar": self.calendar_provider,
            "available": {kind: sorted(names) for kind, names in SUPPORTED.items()},
            "connected": dict(self.providers.get("connected") or {}),
        }


def _normalize(kind: str, value: str | None) -> str:
    aliases = MAIL_ALIASES if kind == "mail" else CALENDAR_ALIASES
    key = (value or "sandbox").strip().lower()
    name = aliases.get(key)
    if name is None:
        raise ProviderError(f"{kind} provider {key!r} is not implemented "
                            f"(available: {sorted(SUPPORTED[kind])})")
    return name


def _connected(db: Database, provider: str, account: str | None) -> bool:
    try:
        return get_credential(db, provider, account or None,
                              connected_only=True) is not None
    except Exception:  # noqa: BLE001 - status must never break wiring
        return False


def build_integrations(cfg: Config, db: Database, *, key_material: str = "") -> Integrations:
    mail = _normalize("mail", cfg.mail_provider)
    calendar = _normalize("calendar", cfg.calendar_provider)
    material = (key_material or cfg.token_encryption_key or cfg.session_secret or "").strip()
    account = cfg.integration_account or None

    if mail == "sandbox":
        mail_source: MailSource = SandboxMailSource(cfg)
        mail_sender: MailSender = SandboxMailSender(cfg)
    elif mail == "gmail":
        mail_source = GmailMailSource(db, cfg, material, account)
        mail_sender = GmailMailSender(db, cfg, material, account)
    else:
        mail_source = GraphMailSource(db, cfg, material, account)
        mail_sender = GraphMailSender(db, cfg, material, account)

    if calendar == "sandbox":
        calendar_adapter: CalendarProvider = SandboxCalendar(db)
    elif calendar == "google":
        calendar_adapter = GoogleCalendar(db, cfg, material, account)
    else:
        calendar_adapter = GraphCalendar(db, cfg, material, account)

    connected = {}
    for kind, adapter in (("mail", mail), ("calendar", calendar)):
        provider = (MAIL_PROVIDER_FOR_ADAPTER.get(adapter)
                    or CALENDAR_PROVIDER_FOR_ADAPTER.get(adapter) or "sandbox")
        connected[kind] = (adapter == "sandbox") or _connected(db, provider, account)
    return Integrations(mail_source=mail_source, mail_sender=mail_sender,
                        calendar=calendar_adapter,
                        providers={"mail": mail, "calendar": calendar,
                                   "connected": connected})


__all__ = ["Integrations", "build_integrations", "SUPPORTED"]
