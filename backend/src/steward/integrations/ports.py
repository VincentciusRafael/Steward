"""Ports (protocols) and value objects for mail and calendar integrations.

A port describes capabilities, never a vendor. Adapters implement these protocols and
are validated at the boundary, so a new provider cannot widen what the agent can do:
the policy engine still gates every side effect.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable


class ProviderError(Exception):
    """An integration provider failed or is not configured/implemented."""


@dataclass(frozen=True)
class InboundMail:
    uid: str
    raw: bytes
    received_at: datetime
    source: str = "sandbox"


@dataclass(frozen=True)
class OutboundMail:
    to: str
    subject: str
    body: str
    in_reply_to: str = ""


@dataclass(frozen=True)
class SentMail:
    message_id: str
    to: str
    path: str = ""


@dataclass(frozen=True)
class CalendarEventData:
    uid: str
    summary: str
    start: datetime
    end: datetime
    status: str = "TENTATIVE"
    rrule: str | None = None


@dataclass(frozen=True)
class BusyBlock:
    start: datetime
    end: datetime
    summary: str = ""


@runtime_checkable
class MailSource(Protocol):
    """Fetches raw RFC822 messages from a mailbox."""
    name: str

    def fetch(self, limit: int = 20) -> list[InboundMail]:
        ...


@runtime_checkable
class MailSender(Protocol):
    """Sends an already-approved reply. Never called without human/policy approval."""
    name: str

    def send(self, message: OutboundMail) -> SentMail:
        ...


@runtime_checkable
class CalendarProvider(Protocol):
    """Reads availability and manages events on a calendar."""
    name: str

    def list_events(self, start: datetime, end: datetime) -> list[CalendarEventData]:
        ...

    def free_busy(self, start: datetime, end: datetime) -> list[BusyBlock]:
        ...

    def create_event(self, event: CalendarEventData) -> CalendarEventData:
        ...

    def update_event(self, uid: str, **changes) -> CalendarEventData:
        ...

    def delete_event(self, uid: str) -> bool:
        ...


__all__ = [
    "ProviderError", "InboundMail", "OutboundMail", "SentMail", "CalendarEventData",
    "BusyBlock", "MailSource", "MailSender", "CalendarProvider",
]
