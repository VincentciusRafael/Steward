import base64
import json
import threading
import urllib.error
import urllib.request
from dataclasses import replace

from helpers import REF, SandboxCase, eml

from steward.dashboard import make_server, remote_state
from steward.runner import Runner
from steward.store import SqliteStore


class StoreTests(SandboxCase):
    def setUp(self):
        super().setUp()
        self.store = SqliteStore(self.cfg.home / "state" / "store.db")

    def test_state_trace_and_command_round_trip(self):
        self.store.put_state({"killed": False, "outcomes": {"booked": 1}})
        self.assertEqual(self.store.get_state()["outcomes"], {"booked": 1})
        self.store.put_trace("r1", [{"type": "run_start"}])
        self.assertEqual(self.store.get_trace("r1"), [{"type": "run_start"}])
        self.assertIsNone(self.store.get_trace("missing"))
        self.assertIsNone(self.store.latest_command())
        self.store.request("kill", "test")
        self.assertEqual(self.store.latest_command()["action"], "kill")
        self.store.request("resume", "done")
        self.assertEqual(self.store.latest_command()["action"], "resume")
        with self.assertRaises(ValueError):
            self.store.request("drop_tables", "x")

    def test_remote_state_prefers_the_kill_command(self):
        self.store.put_state({"killed": False, "outcomes": {}})
        self.store.request("kill", "operator")
        state = remote_state(self.store)
        self.assertTrue(state["killed"])
        self.assertEqual(state["kill_reason"], "operator")
        self.store.request("resume", "operator")
        self.assertFalse(remote_state(self.store)["killed"])

    def test_remote_state_reports_an_unreachable_store(self):
        class Broken:
            def get_state(self):
                raise RuntimeError("down")

            def latest_command(self):
                return None

        with self.assertRaises(RuntimeError):
            remote_state(Broken())

    def test_remote_kill_stops_the_runner(self):
        cfg = replace(self.cfg, store_path=self.cfg.home / "state" / "store.db")
        self.store.request("kill", "remote")
        res = Runner(cfg).process_file(self.deliver("a.eml", eml(mid="<s1@x>")))
        self.assertEqual(res.outcome, "halted")

    def test_runner_publishes_state_and_trace(self):
        cfg = replace(self.cfg, store_path=self.cfg.home / "state" / "store.db")
        res = Runner(cfg, now=lambda: REF).process_file(self.deliver("a.eml", eml(mid="<s2@x>")))
        self.assertEqual(res.outcome, "booked")
        self.assertEqual(self.store.get_state()["outcomes"].get("booked"), 1)
        self.assertTrue(self.store.get_trace(res.run_id))


class RemoteDashboardTests(SandboxCase):
    def setUp(self):
        super().setUp()
        self.store = SqliteStore(self.cfg.home / "state" / "store.db")
        self.store.put_state({"killed": False, "outcomes": {"booked": 2}, "runs": [], "events": []})
        self.cfg = replace(self.cfg, dashboard_token="s3cret")
        self.srv = make_server(self.cfg, 0, self.store)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def req(self, path, method="GET", headers=None, auth=True):
        h = dict(headers or {})
        if auth:
            h["Authorization"] = "Basic " + base64.b64encode(b"steward:s3cret").decode()
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method,
                                   headers=h, data=b"" if method == "POST" else None)
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, resp.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_state_requires_authentication(self):
        self.assertEqual(self.req("/api/state", auth=False)[0], 401)
        self.assertEqual(self.req("/api/state",
                                  headers={"Authorization": "Basic " +
                                           base64.b64encode(b"steward:wrong").decode()},
                                  auth=False)[0], 401)
        code, body = self.req("/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["outcomes"]["booked"], 2)

    def test_kill_and_resume_go_through_the_store(self):
        self.assertEqual(self.req("/api/kill", "POST")[0], 403)       # needs X-Steward
        self.assertEqual(self.req("/api/kill", "POST", {"X-Steward": "1"})[0], 200)
        self.assertEqual(self.store.latest_command()["action"], "kill")
        self.assertTrue(json.loads(self.req("/api/state")[1])["killed"])
        self.assertEqual(self.req("/api/resume", "POST", {"X-Steward": "1"})[0], 200)
        self.assertFalse(json.loads(self.req("/api/state")[1])["killed"])

    def test_run_trace_comes_from_the_store(self):
        self.store.put_trace("abc", [{"ts": "00:00:00", "type": "run_start", "data": {}}])
        code, body = self.req("/api/run/abc")
        self.assertEqual(code, 200)
        self.assertIn("run_start", body)
