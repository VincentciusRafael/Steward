import json
import threading
import urllib.error
import urllib.request

from helpers import SandboxCase, eml
from steward.dashboard import make_server


class DashboardTests(SandboxCase):
    def setUp(self):
        super().setUp()
        self.runner.process_file(self.deliver("a.eml", eml(subject="<script>alert(1)</script>")))
        self.srv = make_server(self.cfg, 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def req(self, path, method="GET", headers=None):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method,
                                   headers=headers or {}, data=b"" if method == "POST" else None)
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, resp.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_state_and_page(self):
        code, body = self.req("/api/state")
        s = json.loads(body)
        self.assertEqual(code, 200)
        self.assertTrue(s["audit_ok"])
        self.assertEqual(s["outcomes"].get("booked"), 1)
        self.assertEqual(len(s["calendar"]), 2)
        code, page = self.req("/")
        self.assertIn("textContent", page)
        self.assertNotIn("innerHTML", page)       # untrusted text never goes through innerHTML

    def test_foreign_host_rejected(self):
        self.assertEqual(self.req("/api/state", headers={"Host": "evil.example.com"})[0], 403)

    def test_favicon_is_served_when_present(self):
        self.assertEqual(self.req("/favicon.png")[0], 404)
        (self.cfg.home / "docs").mkdir()
        (self.cfg.home / "docs" / "steward-app-icon.png").write_bytes(b"png")
        self.assertEqual(self.req("/favicon.png")[0], 200)

    def test_kill_needs_header_and_works(self):
        self.assertEqual(self.req("/api/kill", "POST")[0], 403)
        self.assertEqual(self.req("/api/kill", "POST", {"X-Steward": "1",
                                                          "Origin": "http://evil.com"})[0], 403)
        self.assertEqual(self.req("/api/kill", "POST", {"X-Steward": "1"})[0], 200)
        self.assertTrue(json.loads(self.req("/api/state")[1])["killed"])
        self.assertEqual(self.req("/api/resume", "POST", {"X-Steward": "1"})[0], 200)
        self.assertFalse(json.loads(self.req("/api/state")[1])["killed"])


class ResetTests(SandboxCase):
    def test_demo_reset_requires_yes_and_wipes(self):
        from steward.cli import main
        self.runner.process_file(self.deliver("a.eml", eml()))
        self.assertEqual(main(["--home", str(self.cfg.home), "demo-reset"]), 1)
        self.assertTrue(self.cfg.audit_path.exists())
        self.assertEqual(main(["--home", str(self.cfg.home), "demo-reset", "--yes"]), 0)
        self.assertFalse(self.cfg.audit_path.exists())
        self.assertFalse(self.cfg.sandbox.exists())
