import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from helpers import REF  # noqa: F401  (sets sys.path)

from steward.ics import append_event, occurrences, read_calendar_full

UTC = timezone.utc


def event(rrule: str, start: datetime, end: datetime) -> dict:
    return {"uid": "x", "summary": "x", "status": "", "start": start, "end": end,
            "rrule": rrule, "exdates": [], "rdates": []}


class RecurrenceGuardTests(unittest.TestCase):
    def test_rule_that_never_matches_is_reported_not_hung(self):
        # MONTHLY in February on the 31st can never happen. Before the guard this
        # generator looped forever, hanging the whole run.
        ev = event("FREQ=MONTHLY;BYMONTH=2;BYMONTHDAY=31",
                   datetime(2026, 1, 31, 14, tzinfo=UTC), datetime(2026, 1, 31, 15, tzinfo=UTC))
        with patch("steward.ics._MAX_ITER", 50):
            with self.assertRaises(ValueError):
                occurrences(ev, datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 12, 31, tzinfo=UTC))

    def test_yearly_rule_that_never_matches_is_reported(self):
        ev = event("FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=31",
                   datetime(2026, 1, 31, 14, tzinfo=UTC), datetime(2026, 1, 31, 15, tzinfo=UTC))
        with patch("steward.ics._MAX_ITER", 50):
            with self.assertRaises(ValueError):
                occurrences(ev, datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 12, 31, tzinfo=UTC))

    def test_normal_recurrence_still_expands(self):
        ev = event("FREQ=WEEKLY;BYDAY=WE",
                   datetime(2026, 11, 4, 14, tzinfo=UTC), datetime(2026, 11, 4, 15, tzinfo=UTC))
        blocks = occurrences(ev, datetime(2026, 11, 25, tzinfo=UTC), datetime(2026, 12, 10, tzinfo=UTC))
        self.assertEqual([s.date().isoformat() for s, _ in blocks], ["2026-11-25", "2026-12-02", "2026-12-09"])


class AppendEventTests(unittest.TestCase):
    def test_missing_trailer_keeps_existing_events(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "calendar.ics"
            path.write_text("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:keep\r\n"
                            "DTSTART:20261202T140000Z\r\nDTEND:20261202T150000Z\r\n"
                            "SUMMARY:Keep\r\nEND:VEVENT\r\n", encoding="utf-8")
            append_event(path, "new", datetime(2026, 12, 3, 14, tzinfo=UTC),
                         datetime(2026, 12, 3, 15, tzinfo=UTC), "New")
            events, bad = read_calendar_full(path)
            self.assertEqual([e["uid"] for e in events], ["keep", "new"])
            self.assertEqual(bad, [])

    def test_normal_append_still_works(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "calendar.ics"
            append_event(path, "one", datetime(2026, 12, 2, 14, tzinfo=UTC),
                         datetime(2026, 12, 2, 15, tzinfo=UTC), "One")
            append_event(path, "two", datetime(2026, 12, 3, 14, tzinfo=UTC),
                         datetime(2026, 12, 3, 15, tzinfo=UTC), "Two")
            events, _ = read_calendar_full(path)
            self.assertEqual([e["uid"] for e in events], ["one", "two"])


if __name__ == "__main__":
    unittest.main()
