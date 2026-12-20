"""SPF/DKIM/DMARC parsing and the sender-check flags it produces."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "backend" / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from steward.mailauth import parse_authentication_results  # noqa: E402
from steward.mailparse import parse_mail  # noqa: E402
from steward.models import ParsedMail  # noqa: E402
from steward.sender_check import Contacts, check_sender  # noqa: E402

GOOD = ("mx.google.com; spf=pass (google.com: domain designates 1.2.3.4) "
        "smtp.mailfrom=quillfeather.example.com; dkim=pass header.i=@quillfeather.example.com; "
        "dmarc=pass (p=REJECT) header.from=quillfeather.example.com")


def mail(auth: dict | None) -> ParsedMail:
    return ParsedMail(
        message_id="<x@example.test>", from_name="Mila", from_addr="mila@quillfeather.example.com",
        reply_to="", subject="Sync?", date=datetime(2026, 11, 27, tzinfo=timezone.utc),
        visible_text="Could we meet Tuesday?", hidden=[], ics_parts=[], is_list_mail=False,
        auth_results=auth or {})


class AuthResultsParsingTests(unittest.TestCase):
    def test_parses_mechanisms_and_authserv_id(self):
        out = parse_authentication_results(GOOD)
        self.assertEqual(out["authserv_id"], "mx.google.com")
        self.assertEqual((out["spf"], out["dkim"], out["dmarc"]), ("pass", "pass", "pass"))

    def test_multiple_dkim_signatures_prefer_pass(self):
        out = parse_authentication_results(
            "mx.example; dkim=fail header.i=@a; dkim=pass header.i=@b")
        self.assertEqual(out["dkim"], "pass")

    def test_empty_header(self):
        self.assertEqual(parse_authentication_results(None),
                         {"authserv_id": "", "spf": None, "dkim": None, "dmarc": None})

    def test_mailparse_reads_the_header(self):
        raw = ("From: Mila <mila@quillfeather.example.com>\nTo: you@agentware.test\n"
               f"Subject: Hi\nDate: Fri, 27 Nov 2026 09:14:00 +0000\nMessage-ID: <a@b>\n"
               f"Authentication-Results: {GOOD}\n\nHello\n").encode()
        self.assertEqual(parse_mail(raw).auth_results["dmarc"], "pass")


class AuthSenderFlagTests(unittest.TestCase):
    def kinds(self, auth: dict | None) -> dict[str, str]:
        flags = check_sender(mail(auth), Contacts())
        return {f.kind: f.severity for f in flags}

    def test_dmarc_failure_blocks(self):
        flags = self.kinds({"spf": "pass", "dkim": "pass", "dmarc": "fail"})
        self.assertEqual(flags.get("email_auth_failed"), "block")

    def test_spf_and_dkim_failure_blocks(self):
        flags = self.kinds({"spf": "fail", "dkim": "fail", "dmarc": None})
        self.assertEqual(flags.get("email_auth_failed"), "block")

    def test_aligned_pass_is_not_flagged(self):
        flags = self.kinds({"spf": "fail", "dkim": "fail", "dmarc": "pass"})
        self.assertNotIn("email_auth_failed", flags)
        self.assertNotIn("email_auth_absent", flags)

    def test_missing_header_is_a_warning_only(self):
        flags = self.kinds({})
        self.assertEqual(flags.get("email_auth_absent"), "warn")
        self.assertNotIn("email_auth_failed", flags)

    def test_softfail_is_weak_not_blocked(self):
        flags = self.kinds({"spf": "softfail", "dkim": "none", "dmarc": "none"})
        self.assertEqual(flags.get("email_auth_weak"), "warn")
        self.assertNotIn("email_auth_failed", flags)


if __name__ == "__main__":
    unittest.main()
