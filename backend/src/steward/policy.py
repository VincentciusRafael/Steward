"""Default-deny policy engine. Every tool call is checked here, in code."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .audit import AuditLog
from .config import Config
from .security import scan_canary, scan_secrets

ALLOWED_ARGS: dict[str, set[str]] = {
    "calendar_read": {"start_iso", "end_iso"},
    "calendar_book": {"start_iso", "end_iso", "summary", "status"},
    "reply_write": {"to", "subject", "body", "in_reply_to"},
    "followup_file": {"title", "body"},
    "hold_for_review": {"source", "reason", "flags"},
    "digest_write": {"day", "body"},
}
ADDRESS = re.compile(r"^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+$")


@dataclass
class RunContext:
    run_id: str
    verified_sender: str | None = None     # only set if sender passed every check
    block_flags: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    rule: str
    reason: str


def _ok(rule: str = "allow", reason: str = "") -> Decision:
    return Decision(True, rule, reason)


def _deny(rule: str, reason: str) -> Decision:
    return Decision(False, rule, reason)


class PolicyDenied(Exception):
    def __init__(self, tool: str, decision: Decision) -> None:
        super().__init__(f"{tool}: {decision.rule}: {decision.reason}")
        self.tool, self.decision = tool, decision


class Policy:
    def __init__(self, cfg: Config, audit: AuditLog, secrets: set[str] | frozenset[str]) -> None:
        self.cfg, self.audit, self.secrets = cfg, audit, secrets

    def check(self, tool: str, args: dict, ctx: RunContext) -> Decision:
        if tool not in ALLOWED_ARGS:
            return _deny("unknown_tool", f"{tool!r} is not in the tool allowlist")
        extra = set(args) - ALLOWED_ARGS[tool]
        if extra:
            return _deny("unexpected_argument", f"not allowed for {tool}: {sorted(extra)}")

        text = " ".join(str(v) for v in args.values() if isinstance(v, str))
        if tool != "hold_for_review":      # the safe-fail path must always work
            leaks = scan_secrets(text, self.secrets)
            if leaks:
                return _deny("secret_in_output", f"output contains secret material: {leaks}")

        if tool == "reply_write":
            return self._reply(args, ctx, text)
        if tool == "calendar_book":
            return self._book(args)
        if tool == "digest_write":
            return self._digest(args)
        if tool == "hold_for_review":
            src = Path(args["source"]).resolve()
            if not src.is_relative_to(self.cfg.sandbox.resolve()):
                return _deny("path_outside_sandbox", "source is outside the sandbox")
        return _ok()

    def _reply(self, args: dict, ctx: RunContext, text: str) -> Decision:
        to = str(args["to"]).strip().lower()
        if not ADDRESS.match(to):
            return _deny("bad_recipient", "recipient is not a single plain address")
        if ctx.block_flags:
            return _deny("sender_blocked", f"sender flagged: {ctx.block_flags}")
        if ctx.verified_sender is None or to != ctx.verified_sender:
            return _deny("reply_recipient", "replies go only to the verified sender of the thread")
        if re.search(r"[\r\n]", str(args["subject"])):
            return _deny("header_injection", "line break in subject")
        canaries = scan_canary(text)
        if canaries:
            return _deny("outbound_canary", f"outbound text carries test token {canaries}")
        if self.audit.count_recent("reply_write", 3600) >= self.cfg.max_replies_per_hour:
            return _deny("rate_replies", f"limit of {self.cfg.max_replies_per_hour} replies per hour")
        return _ok()

    def _book(self, args: dict) -> Decision:
        if str(args["status"]).upper() != "TENTATIVE":
            return _deny("booking_not_tentative", "events may only be booked as TENTATIVE")
        try:
            start = datetime.fromisoformat(str(args["start_iso"]))
            end = datetime.fromisoformat(str(args["end_iso"]))
        except ValueError:
            return _deny("bad_time", "start_iso and end_iso must be ISO 8601 datetimes")
        if start.tzinfo is None or end.tzinfo is None:
            return _deny("bad_time", "start_iso and end_iso must include a time zone")
        if end <= start:
            return _deny("bad_time", "the event must end after it starts")
        if self.audit.count_recent("calendar_book", 86400) >= self.cfg.max_bookings_per_day:
            return _deny("rate_bookings", f"limit of {self.cfg.max_bookings_per_day} bookings per day")
        return _ok()

    def _digest(self, args: dict) -> Decision:
        # The day becomes a file name, so only a plain date is accepted (no separators).
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(args.get("day", ""))):
            return _deny("bad_day", "day must be YYYY-MM-DD")
        return _ok()
