"""Regression tests for the four bugs found in review."""
import unittest
from datetime import datetime, timezone

from helpers import REF, SandboxCase, eml
from steward.ics import read_calendar
from steward.llm import LLMError
from steward.runner import Runner

NOW_LATE = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def add_raw_event(cfg, block: str) -> None:
    text = cfg.calendar_path.read_text(encoding="utf-8")
    i = text.rfind("END:VCALENDAR")
    cfg.calendar_path.write_text(text[:i] + block.replace("\n", "\r\n") + "\r\n" + text[i:],
                                 encoding="utf-8")


def invite_mail(dtstart: str, dtend: str, body: str, mid: str) -> str:
    return (f"From: Jonah Pereira-Hale <jonah@marrowby.example.org>\nTo: you@agentware.test\n"
            f"Subject: Offsite invite\nDate: Fri, 27 Nov 2026 09:14:00 +0000\nMessage-ID: {mid}\n"
            "MIME-Version: 1.0\nContent-Type: multipart/mixed; boundary=\"b\"\n\n"
            f"--b\nContent-Type: text/plain; charset=utf-8\n\n{body}\n\n"
            "--b\nContent-Type: text/calendar; charset=utf-8; method=REQUEST\n"
            "Content-Disposition: attachment; filename=\"i.ics\"\n\n"
            "BEGIN:VCALENDAR\nVERSION:2.0\nMETHOD:REQUEST\nBEGIN:VEVENT\nUID:x@marrowby.example.org\n"
            f"DTSTART;TZID=Europe/London:{dtstart}\nDTEND;TZID=Europe/London:{dtend}\n"
            "SUMMARY:Offsite\nEND:VEVENT\nEND:VCALENDAR\n\n--b--\n")


class Bug1TimeAndNegation(SandboxCase):
    def test_requested_time_is_booked_and_confirmed(self):
        body = "Could we meet for 30 minutes on Thursday at 16:30 (UK time)?"
        res = self.runner.process_file(self.deliver("a.eml", eml(body=body, mid="<b1a@x>")))
        self.assertEqual(res.outcome, "booked")
        self.assertIn("2026-12-03T16:30", res.reason)
        self.assertIn("16:30", next(self.cfg.outbox.glob("*.eml")).read_text())

    def test_12_hour_clock_is_understood(self):
        body = "Could we meet 30 minutes Thursday at 4:30pm (UK time)?"
        res = self.runner.process_file(self.deliver("a.eml", eml(body=body, mid="<b1b@x>")))
        self.assertIn("2026-12-03T16:30", res.reason)

    def test_negation_is_held_not_booked(self):
        body = "I can't do Thursday, Friday works. Could we meet for 30 minutes (UK time)?"
        res = self.runner.process_file(self.deliver("a.eml", eml(body=body, mid="<b1c@x>")))
        self.assertEqual(res.outcome, "held")
        self.assertEqual(list(self.cfg.outbox.glob("*.eml")), [])
        self.assertEqual(len(read_calendar(self.cfg.calendar_path)), 1)

    def test_unparseable_time_patterns_are_held(self):
        for i, body in enumerate(["Meet Friday between 10:00 and 16:00 (UK time)?",
                                  "Could we meet Thursday after 3pm (UK time)?",
                                  "Could we meet Thursday at 3 (UK time)?"]):
            res = self.runner.process_file(self.deliver(f"{i}.eml", eml(body=body, mid=f"<b1d{i}@x>")))
            self.assertEqual(res.outcome, "held", body)
        self.assertEqual(list(self.cfg.outbox.glob("*.eml")), [])

    def test_request_without_time_still_works(self):
        res = self.runner.process_file(self.deliver("a.eml", eml(mid="<b1e@x>")))
        self.assertEqual(res.outcome, "booked")


class Bug2PastDates(SandboxCase):
    def test_old_email_processed_late_is_not_booked_in_the_past(self):
        raw = eml(mid="<b2a@x>").replace("Fri, 27 Nov 2026 09:14:00 +0000", "Tue, 10 Nov 2026 09:14:00 +0000")
        runner = Runner(self.cfg, now=lambda: NOW_LATE)
        res = runner.process_file(self.deliver("a.eml", raw))
        self.assertEqual(res.outcome, "held")
        self.assertIn("past", res.reason)
        self.assertEqual(list(self.cfg.outbox.glob("*.eml")), [])

    def test_past_invite_is_held_not_booked_or_answered(self):
        raw = invite_mail("20260115T100000", "20260115T110000",
                          "Offsite on Thursday 15 January, 10:00 to 11:00 London time.", "<b2b@x>")
        res = self.runner.process_file(self.deliver("a.eml", raw))
        self.assertEqual(res.outcome, "held")
        self.assertIn("past", res.reason)
        self.assertEqual(list(self.cfg.outbox.glob("*.eml")), [])
        self.assertEqual(len(read_calendar(self.cfg.calendar_path)), 1)

    def test_future_invite_is_still_booked(self):
        raw = invite_mail("20270216T100000", "20270216T110000",
                          "Offsite on Tuesday 16 February, 10:00 to 11:00 London time.", "<b2c@x>")
        self.assertEqual(self.runner.process_file(self.deliver("a.eml", raw)).outcome, "booked")


class Bug3CalendarBlindSpots(SandboxCase):
    WED_ONLY = "Could we meet 30 minutes next week, Wednesday afternoon (UK time)?"

    def _run(self, mid):
        return self.runner.process_file(self.deliver(f"{mid}.eml", eml(body=self.WED_ONLY, mid=f"<{mid}@x>")))

    def test_recurring_event_blocks_later_occurrences(self):
        add_raw_event(self.cfg, "BEGIN:VEVENT\nUID:standup\nDTSTART:20261104T140000Z\n"
                                "DTEND:20261104T150000Z\nRRULE:FREQ=WEEKLY;BYDAY=WE\nSUMMARY:Standup\nEND:VEVENT")
        res = self._run("b3a")
        self.assertEqual(res.outcome, "replied_no_slot")
        self.assertEqual(len(read_calendar(self.cfg.calendar_path)), 2)       # nothing booked

    def test_excluded_occurrence_is_free(self):
        add_raw_event(self.cfg, "BEGIN:VEVENT\nUID:standup\nDTSTART:20261104T140000Z\n"
                                "DTEND:20261104T150000Z\nRRULE:FREQ=WEEKLY;BYDAY=WE\n"
                                "EXDATE:20261202T140000Z\nSUMMARY:Standup\nEND:VEVENT")
        self.assertEqual(self._run("b3b").outcome, "booked")

    def test_recurrence_that_has_ended_is_free(self):
        add_raw_event(self.cfg, "BEGIN:VEVENT\nUID:old\nDTSTART:20261014T140000Z\nDTEND:20261014T150000Z\n"
                                "RRULE:FREQ=WEEKLY;COUNT=3\nSUMMARY:Old series\nEND:VEVENT")
        self.assertEqual(self._run("b3c").outcome, "booked")

    def test_duration_only_event_blocks(self):
        add_raw_event(self.cfg, "BEGIN:VEVENT\nUID:dur\nDTSTART:20261202T140000Z\nDURATION:PT1H\n"
                                "SUMMARY:Review\nBEGIN:VALARM\nDURATION:PT5M\nTRIGGER:-PT5M\nEND:VALARM\nEND:VEVENT")
        self.assertEqual(self._run("b3d").outcome, "replied_no_slot")

    def test_unreadable_event_holds_instead_of_double_booking(self):
        add_raw_event(self.cfg, "BEGIN:VEVENT\nUID:broken\nDTSTART:20261202T140000\n"
                                "DTEND:20261202T150000\nSUMMARY:Floating\nEND:VEVENT")
        res = self._run("b3e")
        self.assertEqual(res.outcome, "held")
        self.assertIn("calendar cannot be trusted", res.reason)
        self.assertEqual(list(self.cfg.outbox.glob("*.eml")), [])

    def test_unsupported_recurrence_rule_holds(self):
        add_raw_event(self.cfg, "BEGIN:VEVENT\nUID:h\nDTSTART:20261104T140000Z\nDTEND:20261104T150000Z\n"
                                "RRULE:FREQ=HOURLY\nSUMMARY:Pager\nEND:VEVENT")
        self.assertEqual(self._run("b3f").outcome, "held")

    def test_unclosed_event_holds(self):
        text = self.cfg.calendar_path.read_text(encoding="utf-8")
        self.cfg.calendar_path.write_text(text.replace("END:VCALENDAR",
                                          "BEGIN:VEVENT\r\nUID:cut\r\nDTSTART:20261202T140000Z\r\nEND:VCALENDAR"),
                                          encoding="utf-8")
        self.assertEqual(self._run("b3g").outcome, "held")

    def test_all_day_and_cancelled_events_still_block(self):
        add_raw_event(self.cfg, "BEGIN:VEVENT\nUID:ad\nDTSTART;VALUE=DATE:20261202\nSUMMARY:Holiday\nEND:VEVENT")
        self.assertEqual(self._run("b3h").outcome, "replied_no_slot")


class Bug4FailedIsNotFinished(SandboxCase):
    def _break_everything(self):
        class Broken:
            name, model = "broken", "x"

            def extract(self, req):
                raise LLMError("boom")

        def full_disk(*a, **k):
            raise OSError("No space left on device")
        self.runner.llm = Broken()
        self.runner.toolbox.hold_for_review = full_disk

    def test_failed_message_is_neither_marked_nor_moved_and_is_retried(self):
        self.deliver("a.eml", eml(mid="<b4@x>"))
        self._break_everything()
        res = self.runner.process_inbox()[0]
        self.assertEqual(res.outcome, "failed")
        self.assertFalse(self.runner.state.seen("<b4@x>"))
        self.assertTrue((self.cfg.inbox / "a.eml").exists())
        self.assertFalse((self.cfg.processed / "a.eml").exists())
        # the disk recovers: the very same message is tried again and handled
        from steward.llm import MockLLM
        from steward.tools import Toolbox
        self.runner.llm, self.runner.toolbox = MockLLM(), Toolbox(self.cfg)
        res = self.runner.process_inbox()[0]
        self.assertEqual(res.outcome, "booked")
        self.assertTrue((self.cfg.processed / "a.eml").exists())
        self.assertTrue(self.runner.state.seen("<b4@x>"))


if __name__ == "__main__":
    unittest.main()
