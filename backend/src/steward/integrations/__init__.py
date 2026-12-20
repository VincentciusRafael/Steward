"""Provider-agnostic integration points for mail and calendar.

The agent core never talks to a mail or calendar vendor directly. It uses these
ports; concrete adapters (sandbox, Gmail, Microsoft Graph, Google Calendar) live
alongside them and are selected by the factory in `integrations.factory`.
"""
from .ports import (BusyBlock, CalendarEventData, CalendarProvider, InboundMail,
                    MailSender, MailSource, OutboundMail, ProviderError, SentMail)
from .sandbox import SandboxCalendar, SandboxMailSender, SandboxMailSource
from .gmail import GmailMailSender, GmailMailSource
from .google_calendar import GoogleCalendar
from .graph import GraphCalendar, GraphMailSender, GraphMailSource

__all__ = [
    "BusyBlock", "CalendarEventData", "CalendarProvider", "InboundMail",
    "MailSender", "MailSource", "OutboundMail", "ProviderError", "SentMail",
    "SandboxCalendar", "SandboxMailSender", "SandboxMailSource",
    "GmailMailSource", "GmailMailSender", "GoogleCalendar",
    "GraphMailSource", "GraphMailSender", "GraphCalendar",
]
