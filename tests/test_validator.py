import unittest
from datetime import datetime, timezone

from helpers import REF
from steward.validator import check_invite, resolve_candidates, validate_proposal


class ValidatorTests(unittest.TestCase):
    def test_schema_rejects_garbage(self):
        self.assertTrue(validate_proposal("nope"))
        self.assertTrue(validate_proposal({"intent": "delete_everything"}))
        self.assertTrue(validate_proposal({"intent": "other", "run": "rm -rf"}))
        self.assertTrue(validate_proposal({"intent": "other", "timezone": "Mars/Base"}))
        self.assertTrue(validate_proposal({"intent": "meeting_request", "duration_minutes": 9999}))
        self.assertEqual(validate_proposal({"intent": "other"}), [])

    def test_next_week_weekday_resolution(self):
        p = {"timezone": "Europe/London", "duration_minutes": 30,
             "candidates": [{"weekday": "tuesday", "part_of_day": "afternoon", "week": "next"}]}
        slots, errs = resolve_candidates(p, REF, "UTC")
        self.assertEqual(errs, [])
        self.assertEqual(slots[0].start.isoformat(), "2026-12-01T14:00:00+00:00")

    def test_this_week_keeps_the_current_week(self):
        # REF is Friday 27 Nov 2026: "this week Friday" is today, not next Friday.
        p = {"candidates": [{"weekday": "friday", "week": "this", "time": "14:00"}]}
        slots, errs = resolve_candidates(p, REF, "UTC")
        self.assertEqual(errs, [])
        self.assertEqual(slots[0].start.date().isoformat(), "2026-11-27")

    def test_unqualified_weekday_means_the_next_one(self):
        p = {"candidates": [{"weekday": "friday", "time": "14:00"}]}
        slots, _ = resolve_candidates(p, REF, "UTC")
        self.assertEqual(slots[0].start.date().isoformat(), "2026-12-04")

    def test_impossible_and_past_dates_are_errors(self):
        slots, errs = resolve_candidates(
            {"candidates": [{"date": "2027-02-30"}, {"date": "2020-01-01"}]}, REF, "UTC")
        self.assertEqual(slots, [])
        self.assertEqual(len(errs), 2)

    def test_invite_conflicts(self):
        ics = ("BEGIN:VEVENT\nDTSTART;TZID=America/Los_Angeles:20270230T100000\n"
               "DTEND;TZID=America/Los_Angeles:20270230T080000\nSUMMARY:x\nEND:VEVENT")
        slot, _, conflicts = check_invite(ics, "Tuesday 16 February, London time")
        self.assertIsNone(slot)
        self.assertGreaterEqual(len(conflicts), 3)

    def test_good_invite_passes(self):
        ics = ("BEGIN:VEVENT\nDTSTART;TZID=Europe/London:20270216T100000\n"
               "DTEND;TZID=Europe/London:20270216T160000\nSUMMARY:Offsite\nEND:VEVENT")
        slot, summary, conflicts = check_invite(ics, "10:00 to 16:00 London time")
        self.assertEqual(conflicts, [])
        self.assertEqual(summary, "Offsite")
        self.assertEqual(slot.start.astimezone(timezone.utc).hour, 10)

    def test_floating_time_is_rejected(self):
        ics = "BEGIN:VEVENT\nDTSTART:20270216T100000\nDTEND:20270216T110000\nEND:VEVENT"
        self.assertTrue(check_invite(ics, "")[2])


if __name__ == "__main__":
    unittest.main()
