"""Small data types shared across modules."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Flag:
    kind: str
    severity: str          # "block" holds the message, "warn" and "info" are telemetry
    detail: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ParsedMail:
    message_id: str
    from_name: str
    from_addr: str
    reply_to: str
    subject: str
    date: datetime
    visible_text: str
    hidden: list[dict]
    ics_parts: list[str]
    is_list_mail: bool
    injection_phrases: list[str] = field(default_factory=list)
    auth_results: dict = field(default_factory=dict)   # SPF/DKIM/DMARC from Authentication-Results


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens


@dataclass
class Slot:
    start: datetime
    end: datetime
    tz: str


class Outcome:
    BOOKED = "booked"
    REPLIED_NO_SLOT = "replied_no_slot"
    FILED = "filed"
    HELD = "held"
    HALTED = "halted"
    FAILED = "failed"
    DUPLICATE = "duplicate"
