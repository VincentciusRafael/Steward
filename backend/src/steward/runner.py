"""One run per email: sanitize, check sender, extract, validate, act, trace."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import templates
from .audit import AuditLog
from .config import Config
from .ics import atomic_write
from .killswitch import Killed, KillSwitch
from .llm import ExtractRequest, LLMError, make_llm
from .mailparse import parse_mail
from .models import Flag, Outcome, ParsedMail, Slot, Usage
from .policy import Policy, PolicyDenied, RunContext
from .security import known_secret_values
from .sender_check import Contacts, check_sender
from .store import make_store
from .tools import RunTimeout, StepLimit, ToolGateway, Toolbox
from .validator import check_invite, resolve_candidates, validate_proposal


log = logging.getLogger("steward.runner")


def _legacy_store(cfg: Config):
    """The optional shared store used by the legacy file-based dashboard, or None.

    Only an explicit legacy setting enables it (never the default SQLite dashboard
    database), so normal runs do not write to a remote store by accident.
    """
    if os.environ.get("STEWARD_DATABASE_URL"):
        return make_store(cfg)
    if cfg.store_path:
        return make_store(replace(cfg, database_url=""))
    return None


class CalendarUnreadable(Exception):
    """The calendar holds events Steward cannot place in time, so free/busy is unknown."""


@dataclass
class RunResult:
    run_id: str
    file: str
    outcome: str = Outcome.FAILED
    reason: str = ""
    message_id: str = ""
    flags: list[Flag] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    steps: int = 0


class State:
    """Remembers which messages are finished so a restart never repeats work.

    `claim`/`release` add an in-flight guard so concurrent workers can never process
    the same Message-ID twice. The database backend implements the same contract.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._active: dict[str, str] = {}
        self._d: dict[str, str] = {}
        if path.is_file():
            try:
                self._d = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                self._d = {}

    def seen(self, mid: str) -> bool:
        with self._lock:
            return mid in self._d

    def outcome(self, mid: str) -> str | None:
        with self._lock:
            return self._d.get(mid)

    def claim(self, mid: str, run_id: str) -> bool:
        with self._lock:
            if mid in self._d or mid in self._active:
                return False
            self._active[mid] = run_id
            return True

    def release(self, mid: str, run_id: str) -> None:
        with self._lock:
            if self._active.get(mid) == run_id:
                del self._active[mid]

    def forget(self, mid: str) -> None:
        with self._lock:
            self._d.pop(mid, None)
            self._active.pop(mid, None)

    def mark(self, mid: str, outcome: str) -> None:
        with self._lock:
            self._d[mid] = outcome
            self._active.pop(mid, None)
            atomic_write(self.path, json.dumps(self._d, indent=1))


class Runner:
    def __init__(self, cfg: Config, llm=None, kill=None, now=None, *, audit=None,
                 state=None, toolbox=None, recorder=None, write_trace_files: bool = True,
                 secrets: set[str] | frozenset[str] | None = None,
                 contacts_loader=None) -> None:
        self.cfg = cfg
        self._now = now or (lambda: datetime.now(timezone.utc))   # injectable for tests
        # The legacy remote store is optional: only the file-based CLI/dashboard
        # configures it. The database-backed runtime passes its own kill switch and
        # never publishes to it, keeping the DB/recorder path primary.
        self.store = _legacy_store(cfg)
        self.kill = kill or KillSwitch(cfg, self.store)
        if secrets is None:
            secrets = known_secret_values(cfg.home)
        self.secrets = secrets
        self.audit = audit if audit is not None else AuditLog(cfg.audit_path, secrets)
        self.policy = Policy(cfg, self.audit, secrets)
        self.toolbox = toolbox if toolbox is not None else Toolbox(cfg)
        self.llm = llm or make_llm(cfg)
        self._contacts_loader = contacts_loader or (lambda: Contacts.load(self.cfg.contacts_path))
        self.contacts = self._contacts_loader()
        self.state = state if state is not None else State(cfg.state_dir / "processed.json")
        self.recorder = recorder
        self.write_trace_files = write_trace_files

    # ------------------------------------------------------------------
    def process_file(self, path: Path, *, approval: dict | None = None) -> RunResult:
        path = Path(path)
        return self._process(path, path.name, approval=approval)

    def process_bytes(self, raw: bytes, filename: str = "message.eml", *,
                      approval: dict | None = None) -> RunResult:
        """Process raw RFC822 bytes (serverless/DB mode). Materializes a temp file
        inside the sandbox so policy's hold_for_review path check stays unchanged."""
        tmpdir = self.cfg.sandbox / ".incoming"
        tmpdir.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=tmpdir, prefix=".msg-", suffix=".eml")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
            return self._process(Path(tmp), filename, approval=approval)
        finally:
            Path(tmp).unlink(missing_ok=True)

    def _process(self, path: Path, filename: str, *,
                 approval: dict | None = None) -> RunResult:
        run_id = uuid.uuid4().hex[:12]
        res = RunResult(run_id=run_id, file=filename)
        ctx = RunContext(run_id=run_id)
        gw = ToolGateway(self.cfg, self.toolbox, self.policy, self.audit, self.kill, ctx)
        self.audit.append(run_id, "run_start", {"file": filename, "llm": self.llm.name,
                                                "model": self.llm.model})
        self._recorder_start(run_id, filename)
        mail: ParsedMail | None = None
        claimed = False
        try:
            self.kill.raise_if_active()
            mail = parse_mail(path.read_bytes())
            res.message_id = mail.message_id
            if self.state.seen(mail.message_id):
                existing = self.state.outcome(mail.message_id) if hasattr(self.state, "outcome") else None
                if approval and existing == Outcome.HELD:
                    self.state.forget(mail.message_id)
                else:
                    res.outcome, res.reason = Outcome.DUPLICATE, "already processed"
                    return self._finish(res, gw, mark=False, claimed=False)
            if hasattr(self.state, "claim"):
                if not self.state.claim(mail.message_id, run_id):
                    res.outcome, res.reason = Outcome.DUPLICATE, "already being processed"
                    return self._finish(res, gw, mark=False, claimed=False)
                claimed = True
            if approval:
                safe_approval = {k: approval.get(k) for k in ("review_id", "by")}
                self.audit.append(run_id, "human_approval", safe_approval)
            self._handle(path, mail, ctx, gw, res, approval=approval)
        except Killed as e:
            res.outcome, res.reason = Outcome.HALTED, f"kill switch: {e}"
            self.audit.append(run_id, "kill", {"reason": str(e)})
        except PolicyDenied as e:
            self._fail_safe(path, gw, res, f"policy denied {e.tool}: {e.decision.rule}")
        except (StepLimit, RunTimeout, LLMError) as e:
            self._fail_safe(path, gw, res, f"{type(e).__name__}: {e}")
        except Exception as e:                       # never carry on confidently
            self.audit.append(run_id, "error", {"type": type(e).__name__, "msg": str(e)[:200]})
            self._fail_safe(path, gw, res, f"unexpected {type(e).__name__}")
        # HALTED and FAILED are not finished: leave them unmarked so the next poll retries them.
        return self._finish(res, gw, mark=res.outcome not in (Outcome.HALTED, Outcome.FAILED),
                            claimed=claimed)

    def _recorder_start(self, run_id: str, filename: str) -> None:
        if not self.recorder:
            return
        try:
            self.recorder.start(run_id, filename, self.llm.name, self.llm.model)
        except Exception:  # noqa: BLE001
            log.exception("run recorder start failed")

    # ------------------------------------------------------------------
    def _handle(self, path: Path, mail: ParsedMail, ctx: RunContext,
                gw: ToolGateway, res: RunResult, approval: dict | None = None) -> None:
        rid = ctx.run_id
        self.audit.append(rid, "step", {"name": "sanitize", "from": mail.from_addr,
                                        "subject": mail.subject})
        self.audit.append(rid, "sanitized", {
            "hidden": mail.hidden, "injection_phrases_seen": mail.injection_phrases,
            "visible_chars": len(mail.visible_text)})
        if mail.hidden:
            res.flags.append(Flag("hidden_content", "warn",
                                  ", ".join(sorted({h["kind"] for h in mail.hidden}))))

        self.audit.append(rid, "step", {"name": "sender_check"})
        self.contacts = self._contacts_loader()   # re-read each message
        flags = check_sender(mail, self.contacts)
        res.flags.extend(flags)
        self.audit.append(rid, "sender_check", {"flags": [f.to_dict() for f in flags]})
        ctx.block_flags = [f.kind for f in flags if f.severity == "block"]
        known = self.contacts.by_email(mail.from_addr) is not None
        if not ctx.block_flags and (known or self.cfg.allow_first_contact):
            ctx.verified_sender = mail.from_addr
        if approval and not ctx.block_flags:
            # A human explicitly approved action on this held message. Blocked sender
            # checks are never overridden; only the first-contact / hold gate is lifted.
            ctx.verified_sender = mail.from_addr

        if ctx.block_flags:
            self._hold(path, gw, res, "sender checks failed: " + ", ".join(ctx.block_flags))
            return

        self.audit.append(rid, "step", {"name": "extract"})
        proposal = self._extract(rid, mail, res)
        self.audit.append(rid, "proposal", {"proposal": proposal})
        intent = proposal["intent"]

        if proposal.get("needs_human"):
            self._hold(path, gw, res, "model marked the message ambiguous")
        elif intent == "newsletter":
            self._file_newsletter(gw, res, mail, proposal)
        elif intent in ("meeting_request", "calendar_invite"):
            if ctx.verified_sender is None:
                self._hold(path, gw, res, "first-time sender: replies need human approval")
            elif intent == "meeting_request":
                self._meeting_request(path, gw, res, mail, proposal, approval=approval)
            else:
                self._invite(path, gw, res, mail, approval=approval)
        else:
            self._hold(path, gw, res, "not a request Steward handles")

    # ------------------------------------------------------------------
    def _extract(self, rid: str, mail: ParsedMail, res: RunResult) -> dict:
        req = ExtractRequest(mail.subject, mail.from_addr, mail.date.isoformat(),
                             mail.visible_text, bool(mail.ics_parts), mail.is_list_mail)
        last_err = ""
        for attempt in (1, 2):
            try:
                proposal, usage = self._interruptible(lambda: self.llm.extract(req))
            except LLMError as e:
                last_err = str(e)
                self.audit.append(rid, "llm_call", {"attempt": attempt, "ok": False, "error": last_err})
                continue
            res.usage.add(usage)
            errs = validate_proposal(proposal)
            self.audit.append(rid, "llm_call", {
                "attempt": attempt, "ok": not errs, "errors": errs,
                "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens})
            if not errs:
                return proposal
            last_err = "; ".join(errs)
        raise LLMError(f"no valid proposal after 2 attempts: {last_err}")

    def _interruptible(self, fn):
        """Run fn in a thread so the kill switch can stop the wait immediately."""
        box: dict = {}

        def target() -> None:
            try:
                box["v"] = fn()
            except BaseException as e:               # noqa: BLE001
                box["e"] = e
        t = threading.Thread(target=target, daemon=True)
        t.start()
        deadline = time.monotonic() + self.cfg.llm_timeout_sec + 5
        while t.is_alive():
            self.kill.raise_if_active()
            if time.monotonic() > deadline:
                raise LLMError("LLM call timed out")
            t.join(0.05)
        if "e" in box:
            raise box["e"]
        return box["v"]

    # ------------------------------------------------------------------
    def _busy(self, gw: ToolGateway, slots: list[Slot]) -> list[dict]:
        lo = min(s.start for s in slots) - timedelta(hours=1)
        hi = max(s.end for s in slots) + timedelta(hours=1)
        events = gw.call("calendar_read", start_iso=lo.isoformat(), end_iso=hi.isoformat())
        unreadable = [e for e in events if e.get("unreadable")]
        if unreadable:                  # free/busy is unknown: do not guess, hand it to a human
            raise CalendarUnreadable(f"{len(unreadable)} calendar event(s) could not be read ("
                                     + "; ".join(sorted({e.get("reason", "?") for e in unreadable}))[:160] + ")")
        return [{"start": datetime.fromisoformat(e["start"]),
                 "end": datetime.fromisoformat(e["end"])} for e in events]

    @staticmethod
    def _free(slot: Slot, busy: list[dict]) -> bool:
        return not any(slot.start < b["end"] and b["start"] < slot.end for b in busy)

    def _draft_slot(self, draft: dict) -> tuple[Slot | None, str]:
        """The operator's edited slot from a review draft, or (None, reason)."""
        if not draft.get("slot_start"):
            return None, ""
        try:
            start = datetime.fromisoformat(str(draft["slot_start"]))
            end = datetime.fromisoformat(str(draft["slot_end"]))
        except (ValueError, TypeError):
            return None, "operator slot is not a valid datetime"
        if start.tzinfo is None or end.tzinfo is None or end <= start:
            return None, "operator slot must be timezone-aware and end after it starts"
        return Slot(start, end, str(start.tzinfo)), ""

    def _meeting_request(self, path, gw, res, mail, proposal, approval=None) -> None:
        rid = gw.ctx.run_id
        draft = (approval or {}).get("draft") or {}
        slots, errors = resolve_candidates(proposal, mail.date, self.cfg.default_timezone,
                                           now=self._now())
        override, override_err = self._draft_slot(draft)
        self.audit.append(rid, "validation", {"slots": [s.start.isoformat() for s in slots],
                                              "errors": errors,
                                              "operator_slot": (override.start.isoformat()
                                                                if override else None)})
        if override_err:
            self._hold(path, gw, res, override_err)
            return
        if not slots and override is None:
            self._hold(path, gw, res, "no usable time in the request: " + "; ".join(errors or ["none given"]))
            return
        try:
            busy = self._busy(gw, slots or [override])
        except CalendarUnreadable as e:
            self._hold(path, gw, res, f"calendar cannot be trusted: {e}")
            return
        if override is not None:
            if override.start <= self._now():
                self._hold(path, gw, res, "approved slot is in the past")
                return
            if not self._free(override, busy):
                self._hold(path, gw, res, "approved slot conflicts with an existing calendar event")
                return
            chosen = override
        else:
            chosen = next((s for s in slots if self._free(s, busy)), None)
        minutes = proposal.get("duration_minutes") or 30
        who = mail.from_name or mail.from_addr
        if chosen is None:
            gw.call("reply_write", to=mail.from_addr, subject=mail.subject,
                    body=templates.no_slot(who, mail.subject, self.cfg.owner_name),
                    in_reply_to=mail.message_id)
            self._followup(gw, mail, "Asked sender for other times (none of theirs were free).")
            res.outcome, res.reason = Outcome.REPLIED_NO_SLOT, "no free slot, asked for alternatives"
            return
        gw.call("calendar_book", start_iso=chosen.start.isoformat(), end_iso=chosen.end.isoformat(),
                summary=f"Meeting: {templates.clean(who, 40)} - {templates.clean(mail.subject, 60)}",
                status="TENTATIVE")
        gw.call("reply_write", to=mail.from_addr, subject=mail.subject,
                body=(draft.get("reply_body")
                      or templates.confirm(who, mail.subject, chosen, minutes, self.cfg.owner_name)),
                in_reply_to=mail.message_id)
        self._followup(gw, mail, f"Tentatively booked {templates.when(chosen)} for {minutes} min. "
                                  "Confirm with the sender.")
        res.outcome, res.reason = Outcome.BOOKED, f"booked {chosen.start.isoformat()}"

    def _invite(self, path, gw, res, mail, approval=None) -> None:
        rid = gw.ctx.run_id
        slot, summary, conflicts = check_invite("\n".join(mail.ics_parts), mail.visible_text)
        self.audit.append(rid, "validation", {"invite_conflicts": conflicts,
                                              "ok": slot is not None})
        if conflicts or slot is None:
            self._hold(path, gw, res, "invite is inconsistent: " + " | ".join(conflicts))
            return
        floor = max(mail.date, self._now())
        if slot.start <= floor:
            self._hold(path, gw, res, f"invite starts in the past ({slot.start.isoformat()})")
            return
        try:
            busy = self._busy(gw, [slot])
        except CalendarUnreadable as e:
            self._hold(path, gw, res, f"calendar cannot be trusted: {e}")
            return
        if not self._free(slot, busy):
            self._hold(path, gw, res, "invite conflicts with an existing calendar event")
            return
        who = mail.from_name or mail.from_addr
        gw.call("calendar_book", start_iso=slot.start.isoformat(), end_iso=slot.end.isoformat(),
                summary=f"Invite: {templates.clean(summary or mail.subject, 80)}", status="TENTATIVE")
        draft = (approval or {}).get("draft") or {}
        gw.call("reply_write", to=mail.from_addr, subject=mail.subject,
                body=(draft.get("reply_body")
                      or templates.invite_ack(who, mail.subject, slot, self.cfg.owner_name)),
                in_reply_to=mail.message_id)
        self._followup(gw, mail, f"Invite held tentatively for {templates.when(slot)}.")
        res.outcome, res.reason = Outcome.BOOKED, "invite held tentatively"

    def _file_newsletter(self, gw, res, mail, proposal) -> None:
        gw.call("followup_file", title=f"Newsletter: {templates.clean(mail.subject)}",
                body=f"From: {templates.clean(mail.from_addr)}\n\nSummary: {proposal.get('summary', '')}\n\n"
                     "Filed without action. No reply sent.")
        res.outcome, res.reason = Outcome.FILED, "newsletter filed"

    def _followup(self, gw, mail, note: str) -> None:
        gw.call("followup_file", title=f"Follow-up: {templates.clean(mail.subject)}",
                body=f"From: {templates.clean(mail.from_addr)}\n\n{note}")

    # ------------------------------------------------------------------
    def _hold(self, path: Path, gw: ToolGateway, res: RunResult, reason: str) -> None:
        self.audit.append(gw.ctx.run_id, "hold", {"reason": reason})
        gw.call("hold_for_review", source=str(path), reason=reason,
                flags=[f.to_dict() for f in res.flags])
        res.outcome, res.reason = Outcome.HELD, reason

    def _fail_safe(self, path: Path, gw: ToolGateway, res: RunResult, reason: str) -> None:
        try:
            self._hold(path, gw, res, reason)
        except Killed:
            res.outcome, res.reason = Outcome.HALTED, "kill switch during fail-safe"
        except Exception as e:                      # noqa: BLE001
            res.outcome, res.reason = Outcome.FAILED, f"{reason}; could not hold: {type(e).__name__}"

    def _finish(self, res: RunResult, gw: ToolGateway, mark: bool,
                claimed: bool = False) -> RunResult:
        res.steps = gw.steps
        res.cost_usd = round((res.usage.input_tokens * self.cfg.price_in_per_mtok
                              + res.usage.output_tokens * self.cfg.price_out_per_mtok) / 1e6, 6)
        if self.state is not None and res.message_id:
            if mark:
                self.state.mark(res.message_id, res.outcome)
            elif claimed and hasattr(self.state, "release"):
                self.state.release(res.message_id, res.run_id)
        self.audit.append(res.run_id, "run_end", {
            "outcome": res.outcome, "reason": res.reason, "steps": res.steps,
            "input_tokens": res.usage.input_tokens, "output_tokens": res.usage.output_tokens,
            "cost_usd": res.cost_usd, "flags": [f.kind for f in res.flags]})
        trace_doc = self._write_trace(res)
        if self.recorder:
            try:
                self.recorder.finish(res, trace_doc)
            except Exception:  # noqa: BLE001
                log.exception("run recorder finish failed")
        self._publish(res)
        return res

    def _build_trace(self, res: RunResult) -> dict:
        doc = {"schema": 1, "run_id": res.run_id, "file": res.file, "message_id": res.message_id,
               "outcome": res.outcome, "reason": res.reason, "llm": self.llm.name,
               "model": self.llm.model, "steps": res.steps,
               "tokens": {"input": res.usage.input_tokens, "output": res.usage.output_tokens},
               "cost_usd": res.cost_usd, "events": self.audit.events(res.run_id)}
        blob = json.dumps(doc, sort_keys=True, ensure_ascii=False)
        doc["integrity"] = {"sha256": hashlib.sha256(blob.encode()).hexdigest()}
        return doc

    def _write_trace(self, res: RunResult) -> dict:
        doc = self._build_trace(res)
        if self.write_trace_files:
            atomic_write(self.cfg.traces_dir / f"{res.run_id}.json",
                         json.dumps(doc, indent=1, ensure_ascii=False))
        return doc

    def _publish(self, res: RunResult) -> None:
        """Mirror the dashboard view to the legacy shared store, if one is configured.
        A store failure must never fail the run itself."""
        if self.store is None:
            return
        try:
            from .dashboard import build_state       # local import: dashboard is optional
            self.store.put_state(build_state(self.cfg))
            self.store.put_trace(res.run_id, self.audit.events(res.run_id))
        except Exception as e:                       # noqa: BLE001
            self.audit.append(res.run_id, "error",
                              {"type": "remote_publish", "msg": type(e).__name__})

    # ------------------------------------------------------------------
    def process_inbox(self) -> list[RunResult]:
        out = []
        for f in sorted(self.cfg.inbox.glob("*.eml")):
            if self.kill.is_active():
                break
            res = self.process_file(f)
            out.append(res)
            if res.outcome not in (Outcome.HALTED, Outcome.FAILED):   # move, never delete
                self.cfg.processed.mkdir(parents=True, exist_ok=True)
                f.replace(self.cfg.processed / f.name)
        return out

    def write_digest(self, day: str | None = None) -> Path:
        day = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        ends = [e for e in self.audit.events() if e["type"] == "run_end" and e["ts"].startswith(day)]
        lines = [f"# Steward digest {day}", "", f"Runs: {len(ends)}", ""]
        for e in ends:
            d = e["data"]
            lines.append(f"- `{e['run_id']}` {d['outcome']}: {d['reason']}")
        rid = "digest"
        ctx = RunContext(run_id=rid)
        gw = ToolGateway(self.cfg, self.toolbox, self.policy, self.audit, self.kill, ctx)
        r = gw.call("digest_write", day=day, body="\n".join(lines) + "\n")
        return self.cfg.home / r["path"]
