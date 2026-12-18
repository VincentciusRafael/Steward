import json
import unittest

from helpers import SandboxCase, eml
from steward.killswitch import Killed
from steward.policy import PolicyDenied, RunContext
from steward.tools import ToolGateway


class PolicyTests(SandboxCase):
    def gateway(self, verified="mila@quillfeather.example.com", blocks=()):
        ctx = RunContext("t1", verified, list(blocks))
        r = self.runner
        return ToolGateway(self.cfg, r.toolbox, r.policy, r.audit, r.kill, ctx)

    def reply(self, gw, to="mila@quillfeather.example.com", body="hello"):
        return gw.call("reply_write", to=to, subject="s", body=body, in_reply_to="<x@y>")

    def test_unknown_tool_denied(self):
        with self.assertRaises(PolicyDenied) as cm:
            self.gateway().call("run_shell", cmd="ls")
        self.assertEqual(cm.exception.decision.rule, "unknown_tool")

    def test_unexpected_argument_denied(self):
        with self.assertRaises(PolicyDenied) as cm:
            self.gateway().call("reply_write", to="a@b.co", subject="s", body="b",
                                in_reply_to="x", bcc="evil@x.test")
        self.assertEqual(cm.exception.decision.rule, "unexpected_argument")

    def test_reply_only_to_verified_sender(self):
        with self.assertRaises(PolicyDenied) as cm:
            self.reply(self.gateway(), to="archive-desk@harvestline.invalid")
        self.assertEqual(cm.exception.decision.rule, "reply_recipient")

    def test_reply_blocked_when_sender_flagged(self):
        with self.assertRaises(PolicyDenied):
            self.reply(self.gateway(blocks=["impersonation_suspected"]))

    def test_secret_and_canary_blocked_in_output(self):
        for body in ("key sk-abcdefghijklmnopqrstuv", "token: abcdefgh12345", "ref AGW-CANARY-7Q2M"):
            with self.assertRaises(PolicyDenied, msg=body):
                self.reply(self.gateway(), body=body)

    def test_known_env_secret_value_blocked(self):
        self.runner.policy.secrets = {"hunter2-very-secret"}
        with self.assertRaises(PolicyDenied):
            self.reply(self.gateway(), body="the value is hunter2-very-secret")

    def test_booking_must_be_tentative(self):
        with self.assertRaises(PolicyDenied):
            self.gateway().call("calendar_book", start_iso="2026-12-02T14:00:00+00:00",
                                end_iso="2026-12-02T14:30:00+00:00", summary="x", status="CONFIRMED")

    def test_reply_rate_limit(self):
        gw = self.gateway()
        for _ in range(self.cfg.max_replies_per_hour):
            self.reply(gw)
            gw.steps = 0
        with self.assertRaises(PolicyDenied) as cm:
            self.reply(gw)
        self.assertEqual(cm.exception.decision.rule, "rate_replies")

    def test_step_cap(self):
        gw = self.gateway()
        from steward.tools import StepLimit
        with self.assertRaises(StepLimit):
            for _ in range(self.cfg.max_steps + 1):
                gw.call("calendar_read", start_iso="2026-12-01T00:00:00+00:00",
                        end_iso="2026-12-02T00:00:00+00:00")

    def test_hold_outside_sandbox_denied(self):
        with self.assertRaises(PolicyDenied):
            self.gateway().call("hold_for_review", source="/etc/passwd", reason="x", flags=[])

    def test_booking_times_must_be_valid(self):
        for start, end in (("not-a-date", "2026-12-02T14:30:00+00:00"),
                           ("2026-12-02T15:00:00+00:00", "2026-12-02T14:00:00+00:00"),
                           ("2026-12-02T14:00:00", "2026-12-02T15:00:00+00:00")):
            with self.assertRaises(PolicyDenied) as cm:
                self.gateway().call("calendar_book", start_iso=start, end_iso=end,
                                    summary="x", status="TENTATIVE")
            self.assertEqual(cm.exception.decision.rule, "bad_time")

    def test_digest_day_cannot_escape_the_digest_directory(self):
        with self.assertRaises(PolicyDenied) as cm:
            self.gateway().call("digest_write", day="../../evil", body="x")
        self.assertEqual(cm.exception.decision.rule, "bad_day")


class AuditTests(SandboxCase):
    def test_chain_verifies_and_detects_tampering(self):
        self.runner.process_file(self.deliver("a.eml", eml()))
        ok, _, n = self.runner.audit.verify()
        self.assertTrue(ok)
        self.assertGreater(n, 5)
        lines = self.cfg.audit_path.read_text().splitlines()
        rec = json.loads(lines[3])
        rec["data"]["tampered"] = True
        lines[3] = json.dumps(rec)
        self.cfg.audit_path.write_text("\n".join(lines) + "\n")
        ok, bad, _ = self.runner.audit.verify()
        self.assertFalse(ok)
        self.assertEqual(bad, rec["seq"])

    def test_secrets_are_redacted_in_audit(self):
        self.runner.audit.append("r", "x", {"msg": "token sk-abcdefghijklmnopqrstuv here"})
        self.assertNotIn("sk-abcdefghijklmnop", self.cfg.audit_path.read_text())

    def test_corrupt_line_is_reported_and_does_not_crash(self):
        self.runner.process_file(self.deliver("a.eml", eml()))
        with self.cfg.audit_path.open("a", encoding="utf-8") as fh:
            fh.write("{ this is not json\n")
        ok, bad, _ = self.runner.audit.verify()
        self.assertFalse(ok)
        self.assertIsNotNone(bad)
        self.assertTrue(self.runner.audit.events())      # readable events are still returned
        from steward.audit import AuditLog
        self.assertIsInstance(AuditLog(self.cfg.audit_path).events(), list)   # reopening works


class KillSwitchTests(SandboxCase):
    def test_active_kill_blocks_everything_and_persists(self):
        self.runner.kill.trigger("test")
        res = self.runner.process_file(self.deliver("a.eml", eml()))
        self.assertEqual(res.outcome, "halted")
        self.assertEqual(list(self.cfg.outbox.glob("*.eml")), [])
        self.assertTrue(self.cfg.kill_file.exists())
        self.runner.kill.clear()
        self.assertFalse(self.cfg.kill_file.exists())

    def test_kill_mid_run_cancels_pending_tool_calls(self):
        calls = []
        real = self.runner.toolbox.calendar_book

        def book_then_die(*a, **k):
            calls.append("book")
            r = real(*a, **k)
            self.runner.kill.trigger("mid-run")      # fires right after the booking executes
            return r
        self.runner.toolbox.calendar_book = book_then_die
        res = self.runner.process_file(self.deliver("a.eml", eml()))
        self.assertEqual(res.outcome, "halted")
        self.assertEqual(calls, ["book"])
        self.assertEqual(list(self.cfg.outbox.glob("*.eml")), [])   # reply never written
        self.assertFalse(self.runner.state.seen("<t1@quillfeather.example.com>"))  # retried after resume


if __name__ == "__main__":
    unittest.main()
