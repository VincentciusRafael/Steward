"""The only code with side effects, behind a gateway that enforces policy and the kill switch."""
from __future__ import annotations

import json
import re
import shutil
import time
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path

from .audit import AuditLog
from .config import Config
from .ics import append_event, atomic_write, occurrences, read_calendar_full
from .killswitch import KillSwitch
from .policy import Decision, Policy, PolicyDenied, RunContext
from .templates import clean


class StepLimit(Exception):
    pass


class RunTimeout(Exception):
    pass


class Toolbox:
    """Every function writes only inside the sandbox."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg

    def calendar_read(self, run_id: str, start_iso: str, end_iso: str) -> list[dict]:
        """Busy blocks overlapping [start, end), recurring events expanded. An event that cannot
        be read is returned as `unreadable` and covering the whole window, never dropped."""
        lo, hi = datetime.fromisoformat(start_iso), datetime.fromisoformat(end_iso)
        events, bad = read_calendar_full(self.cfg.calendar_path)
        out: list[dict] = []
        for e in events:
            try:
                blocks = occurrences(e, lo, hi)
            except ValueError as err:           # recurrence rule we cannot fully expand
                bad.append({"uid": e["uid"], "summary": e["summary"], "reason": str(err)[:120]})
                continue
            out.extend({"uid": e["uid"], "summary": e["summary"], "status": e["status"],
                        "start": s.isoformat(), "end": en.isoformat()} for s, en in blocks)
        out.extend({"uid": b["uid"], "summary": b["summary"], "status": "UNREADABLE",
                    "unreadable": True, "reason": b["reason"],
                    "start": lo.isoformat(), "end": hi.isoformat()} for b in bad)
        return out

    def calendar_book(self, run_id: str, start_iso: str, end_iso: str, summary: str,
                      status: str) -> dict:
        uid = f"steward-{run_id}-{uuid.uuid4().hex[:6]}@agentware.test"
        append_event(self.cfg.calendar_path, uid, datetime.fromisoformat(start_iso),
                     datetime.fromisoformat(end_iso), summary, status.upper())
        return {"uid": uid}

    def reply_write(self, run_id: str, to: str, subject: str, body: str, in_reply_to: str) -> dict:
        msg = EmailMessage()
        msg["From"] = self.cfg.owner_address
        msg["To"] = to
        msg["Subject"] = "Re: " + clean(subject, 120)
        msg["Date"] = format_datetime(datetime.now(timezone.utc))
        msg["Message-ID"] = make_msgid(domain="agentware.test")
        msg["In-Reply-To"] = in_reply_to.strip()[:200].replace("\n", "").replace("\r", "")
        msg["Auto-Submitted"] = "auto-replied"
        msg["X-Steward-Run"] = run_id
        msg.set_content(body)
        path = self.cfg.outbox / f"{run_id}-reply.eml"
        atomic_write(path, msg.as_string())
        return {"path": str(path.relative_to(self.cfg.home)), "to": to}

    def followup_file(self, run_id: str, title: str, body: str) -> dict:
        path = self.cfg.followups / f"{run_id}.md"
        atomic_write(path, f"# {clean(title, 120)}\n\n{body}\n")
        return {"path": str(path.relative_to(self.cfg.home))}

    def hold_for_review(self, run_id: str, source: str, reason: str, flags: list) -> dict:
        self.cfg.review.mkdir(parents=True, exist_ok=True)
        src = Path(source)
        dest = self.cfg.review / f"{run_id}-{src.name}"
        shutil.copyfile(src, dest)
        atomic_write(self.cfg.review / f"{run_id}.json",
                     json.dumps({"run_id": run_id, "file": src.name, "reason": reason,
                                 "flags": flags}, indent=2))
        return {"path": str(dest.relative_to(self.cfg.home))}

    def digest_write(self, run_id: str, day: str, body: str) -> dict:
        safe = re.sub(r"[^0-9A-Za-z._-]", "_", str(day))[:40].strip("._") or "digest"
        path = self.cfg.digests / f"{safe}.md"
        atomic_write(path, body)
        return {"path": str(path.relative_to(self.cfg.home))}


class ToolGateway:
    """kill check -> step/time cap -> policy -> audit -> execute -> audit."""

    def __init__(self, cfg: Config, toolbox: Toolbox, policy: Policy, audit: AuditLog,
                 kill: KillSwitch, ctx: RunContext) -> None:
        self.cfg, self.toolbox, self.policy, self.audit = cfg, toolbox, policy, audit
        self.kill, self.ctx = kill, ctx
        self.steps = 0
        self._deadline = time.monotonic() + cfg.run_timeout_sec

    def call(self, tool: str, **args):
        self.kill.raise_if_active()
        if tool != "hold_for_review":      # holding is the safe exit, never capped
            self.steps += 1
            if self.steps > self.cfg.max_steps:
                raise StepLimit(f"more than {self.cfg.max_steps} tool calls in one run")
            if time.monotonic() > self._deadline:
                raise RunTimeout(f"run exceeded {self.cfg.run_timeout_sec}s")
        decision: Decision = self.policy.check(tool, args, self.ctx)
        self.audit.append(self.ctx.run_id, "policy", {
            "tool": tool, "allowed": decision.allowed, "rule": decision.rule,
            "reason": decision.reason})
        if not decision.allowed:
            raise PolicyDenied(tool, decision)
        self.audit.append(self.ctx.run_id, "tool_call", {"tool": tool, "args": _brief(args)})
        self.kill.raise_if_active()        # a kill between check and execute cancels the call
        try:
            result = getattr(self.toolbox, tool)(self.ctx.run_id, **args)
        except Exception as e:
            self.audit.append(self.ctx.run_id, "tool_result",
                              {"tool": tool, "ok": False, "error": type(e).__name__})
            raise
        self.audit.append(self.ctx.run_id, "tool_result",
                          {"tool": tool, "ok": True, "result": _brief(result)})
        return result


def _brief(obj, limit: int = 300):
    if isinstance(obj, str):
        return obj if len(obj) <= limit else obj[:limit] + "...[truncated]"
    if isinstance(obj, dict):
        return {k: _brief(v, limit) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_brief(v, limit) for v in obj[:20]]
    return obj
