"""Provider-agnostic mail/calendar ports and the sandbox adapters."""
from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "backend" / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from steward.config import Config  # noqa: E402
from steward.db.engine import Database  # noqa: E402
from steward.integrations import (CalendarEventData, CalendarProvider, InboundMail,  # noqa: E402
                                  MailSender, MailSource, OutboundMail, ProviderError,
                                  SandboxCalendar, SandboxMailSender, SandboxMailSource)
from steward.integrations.factory import build_integrations  # noqa: E402

REF = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)


class SandboxMailTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cfg = Config(home=Path(self._tmp.name), owner_address="owner@example.test")
        self.cfg.inbox.mkdir(parents=True)
        self.cfg.outbox.mkdir(parents=True)

    def test_source_reads_the_inbox_in_order_and_respects_the_limit(self):
        for name in ("b.eml", "a.eml", "c.eml"):
            (self.cfg.inbox / name).write_bytes(f"Subject: {name}\r\n\r\nbody".encode())
        source = SandboxMailSource(self.cfg)
        self.assertIsInstance(source, MailSource)
        got = source.fetch(limit=2)
        self.assertEqual([m.uid for m in got], ["a.eml", "b.eml"])
        self.assertIsInstance(got[0], InboundMail)
        self.assertIn(b"a.eml", got[0].raw)
        self.assertEqual(got[0].received_at.tzinfo, timezone.utc)

    def test_sender_writes_a_parseable_reply(self):
        sender = SandboxMailSender(self.cfg)
        self.assertIsInstance(sender, MailSender)
        sent = sender.send(OutboundMail(to="Mila@Example.com", subject="Re: Sync\nBcc: x@y.z",
                                        body="See you Tuesday.", in_reply_to="<m@x>"))
        self.assertEqual(sent.to, "mila@example.com")
        raw = (self.cfg.home / sent.path).read_bytes()
        msg = BytesParser(policy=policy.default).parsebytes(raw)
        self.assertEqual(msg["To"], "mila@example.com")
        self.assertEqual(msg["From"], "owner@example.test")
        self.assertNotIn("\n", msg["Subject"])
        self.assertEqual(msg["In-Reply-To"], "<m@x>")
        self.assertEqual(sent.message_id, msg["Message-ID"])

    def test_sender_rejects_header_injection_and_multiple_recipients(self):
        sender = SandboxMailSender(self.cfg)
        for bad in ("a@b.test, c@d.test", "x@y.test\nBcc: z@w.test", "not-an-address", ""):
            with self.assertRaises(ProviderError, msg=bad):
                sender.send(OutboundMail(to=bad, subject="s", body="b"))


class SandboxCalendarTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database("sqlite://")
        self.addCleanup(self.db.dispose)
        self.cal = SandboxCalendar(self.db)

    def _event(self, **kw) -> CalendarEventData:
        base = dict(uid="", summary="Sync", start=REF, end=REF + timedelta(minutes=30))
        base.update(kw)
        return CalendarEventData(**base)

    def test_is_a_calendar_provider(self):
        self.assertIsInstance(self.cal, CalendarProvider)

    def test_create_list_update_delete_round_trip(self):
        created = self.cal.create_event(self._event())
        self.assertTrue(created.uid)
        listed = self.cal.list_events(REF - timedelta(hours=1), REF + timedelta(hours=1))
        self.assertEqual([e.uid for e in listed], [created.uid])
        self.assertEqual([b.summary for b in self.cal.free_busy(
            REF - timedelta(hours=1), REF + timedelta(hours=1))], ["Sync"])

        updated = self.cal.update_event(created.uid, summary="Moved",
                                        start=REF + timedelta(hours=2),
                                        end=REF + timedelta(hours=3))
        self.assertEqual(updated.summary, "Moved")
        self.assertEqual(self.cal.list_events(REF, REF + timedelta(hours=4))[0].summary, "Moved")

        self.assertTrue(self.cal.delete_event(created.uid))
        self.assertFalse(self.cal.delete_event(created.uid))
        self.assertEqual(self.cal.list_events(REF, REF + timedelta(days=1)), [])

    def test_recurring_events_expand_in_the_window(self):
        created = self.cal.create_event(self._event(rrule="FREQ=WEEKLY;COUNT=3"))
        got = self.cal.list_events(REF - timedelta(days=1), REF + timedelta(days=30))
        self.assertEqual(len(got), 3)
        self.assertTrue(all(e.uid == created.uid for e in got))

    def test_rejects_naive_times_and_bad_ranges(self):
        with self.assertRaises(ProviderError):
            self.cal.create_event(self._event(start=datetime(2026, 11, 27, 12, 0),
                                              end=datetime(2026, 11, 27, 13, 0)))
        with self.assertRaises(ProviderError):
            self.cal.create_event(self._event(end=REF - timedelta(minutes=1)))
        with self.assertRaises(ProviderError):
            self.cal.list_events(REF, REF)

    def test_update_validates_fields_and_bounds(self):
        created = self.cal.create_event(self._event())
        with self.assertRaises(ProviderError):
            self.cal.update_event(created.uid, start=REF + timedelta(hours=1))
        with self.assertRaises(ProviderError):
            self.cal.update_event(created.uid, summary="x", status="CONFIRMED", start=REF + timedelta(hours=2))
        with self.assertRaises(ProviderError):
            self.cal.update_event(created.uid, bogus="nope")
        with self.assertRaises(ProviderError):
            self.cal.update_event("missing")


class FactoryTests(unittest.TestCase):
    def test_builds_the_sandbox_bundle_and_rejects_unknown_providers(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Database("sqlite://")
        self.addCleanup(db.dispose)
        cfg = Config(home=Path(tmp.name))
        bundle = build_integrations(cfg, db)
        self.assertIsInstance(bundle.mail_source, MailSource)
        self.assertIsInstance(bundle.mail_sender, MailSender)
        self.assertIsInstance(bundle.calendar, CalendarProvider)
        self.assertEqual(bundle.summary()["mail"], "sandbox")

        gmail = build_integrations(replace(cfg, mail_provider="gmail",
                                           calendar_provider="google"),
                                   db, key_material="test-key-material-1234")
        self.assertEqual(gmail.summary()["mail"], "gmail")
        self.assertEqual(gmail.summary()["calendar"], "google")
        self.assertFalse(gmail.summary()["connected"]["mail"])

        with self.assertRaises(ProviderError):
            build_integrations(replace(cfg, mail_provider="exchange-1999"), db)
        with self.assertRaises(ProviderError):
            build_integrations(replace(cfg, calendar_provider="lotus-notes"), db)


if __name__ == "__main__":
    unittest.main()
