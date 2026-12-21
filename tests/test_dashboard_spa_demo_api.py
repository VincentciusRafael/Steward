"""API tests for demo seeding/production mode and SPA hosting behaviour."""
from __future__ import annotations

import tempfile
import unittest
from collections import Counter
from pathlib import Path

from fastapi.testclient import TestClient

from api_helpers import (ADMIN_EMAIL, ADMIN_PASSWORD, REF, SESSION_SECRET, ApiCase,
                         make_config)
from steward import auth
from steward.api.app import create_app
from steward.runtime import (DEMO_ADMIN_EMAIL, DEMO_ADMIN_PASSWORD, Runtime)

ADMIN_CAPS = {"read": True, "control": True, "review": True, "inbox": True,
              "calendar": True, "integrations": True, "settings": True, "users": True}


class DemoSeedApiTests(ApiCase):
    cfg_overrides = {"admin_email": "", "admin_password": "", "demo_seed": True}
    seed_demo = True
    bootstrap_admin = False

    def test_demo_credentials_overview_reviews_and_approval(self):
        anon = self.new_client()
        config = anon.get("/api/auth/config").json()
        self.assertEqual(config["environment"], "development")
        self.assertEqual(config["demo_credentials"], {
            "email": DEMO_ADMIN_EMAIL, "password": DEMO_ADMIN_PASSWORD})

        client = self.new_client()
        login = self.login(client, DEMO_ADMIN_EMAIL, DEMO_ADMIN_PASSWORD)
        self.assertEqual(login.json()["user"]["email"], DEMO_ADMIN_EMAIL)
        self.assertEqual(login.json()["user"]["role"], "admin")
        self.assertEqual(login.json()["capabilities"], ADMIN_CAPS)

        ov = client.get("/api/dashboard/overview").json()
        self.assertEqual(ov["agent"]["status"], "running")
        stats = ov["stats"]
        self.assertEqual(stats["runs_total"], 4)
        self.assertEqual(stats["outcomes"], {"booked": 1, "filed": 1, "held": 2})
        self.assertEqual(stats["inbound_total"], 4)
        self.assertEqual(stats["inbound_by_status"], {"processed": 2, "held": 2})
        self.assertEqual(stats["reviews_total"], 2)
        self.assertEqual(stats["reviews_by_status"], {"pending": 2})
        self.assertEqual(stats["pending_reviews"], 2)
        self.assertEqual(stats["calendar_total"], 2)
        self.assertEqual(stats["outbox_total"], 1)
        self.assertEqual(stats["contacts_total"], 3)
        self.assertTrue(ov["audit"]["ok"])
        self.assertIsNone(ov["audit"]["first_bad_seq"])
        # 57 seeded audit events + 1 login event recorded above.
        self.assertEqual(ov["audit"]["events"], 58)
        self.assertEqual(stats["audit_events"], 58)
        self.assertEqual(ov["queue"]["total"], 0)
        self.assertEqual(len(ov["recent_runs"]), 4)
        self.assertEqual(len(ov["pending_reviews"]), 2)
        reasons = " | ".join(r["reason"] for r in ov["pending_reviews"])
        self.assertIn("first-time sender", reasons)
        self.assertIn("credential_request", reasons)
        self.assertEqual(len(ov["upcoming_events"]), 2)
        self.assertTrue(ov["activity"])
        settings_resp = client.get("/api/settings")
        self.assertEqual(settings_resp.status_code, 200)
        for forbidden in (SESSION_SECRET, "steward-demo", ADMIN_PASSWORD):
            self.assertNotIn(forbidden, settings_resp.text)
        self.assertNotIn(SESSION_SECRET, client.get("/api/settings").text)

        runs = client.get("/api/runs").json()
        self.assertEqual(runs["total"], 4)
        self.assertEqual(Counter(i["outcome"] for i in runs["items"]),
                         Counter({"held": 2, "booked": 1, "filed": 1}))
        self.assertTrue(any(i["outcome"] == "filed" for i in runs["items"]))

        reviews = client.get("/api/reviews?status=pending").json()
        self.assertEqual(reviews["total"], 2)
        self.assertEqual(reviews["pending"], 2)
        credential = next(r for r in reviews["items"] if "credential_request" in r["reason"])
        first_contact = next(r for r in reviews["items"]
                             if "first-time sender" in r["reason"])

        # Approving a blocked sender stays held and keeps the review pending.
        blocked = self.post(f"/api/reviews/{credential['id']}/approve", client=client,
                            json={"note": "trying to approve a credential request"})
        self.assertEqual(blocked.status_code, 200, blocked.text)
        self.assertFalse(blocked.json()["resolved"])
        self.assertEqual(blocked.json()["review"]["status"], "pending")
        self.assertEqual(blocked.json()["result"]["outcome"], "held")
        self.assertEqual(client.get("/api/runs").json()["total"], 5)

        # Approving the held first-contact sender resolves the review.
        approved = self.post(f"/api/reviews/{first_contact['id']}/approve", client=client,
                             json={"note": "known to the team"})
        self.assertEqual(approved.status_code, 200, approved.text)
        a = approved.json()
        self.assertTrue(a["resolved"])
        self.assertEqual(a["review"]["status"], "approved")
        self.assertEqual(a["review"]["reviewed_by"], DEMO_ADMIN_EMAIL)
        self.assertIn(a["result"]["outcome"], ("booked", "replied_no_slot"))
        self.assertEqual(a["review"]["resolution_run_id"], a["result"]["run_id"])
        self.assertEqual(a["review"]["resolution_outcome"], a["result"]["outcome"])
        self.assertEqual(client.get("/api/runs").json()["total"], 6)
        self.assertEqual(client.get("/api/reviews?status=pending").json()["total"], 1)
        self.assertEqual(client.get("/api/reviews?status=approved").json()["total"], 1)
        self.assertTrue(client.get("/api/audit/verify").json()["ok"])
        # Demo admin can still see and manage users.
        users = client.get("/api/users").json()
        self.assertEqual(users["total"], 1)
        self.assertEqual(users["items"][0]["email"], DEMO_ADMIN_EMAIL)

    def test_demo_credentials_disappear_after_password_change(self):
        anon = self.new_client()
        self.assertIsNotNone(anon.get("/api/auth/config").json()["demo_credentials"])

        client = self.new_client()
        self.login(client, DEMO_ADMIN_EMAIL, DEMO_ADMIN_PASSWORD)
        uid = client.get("/api/auth/me").json()["user"]["id"]

        changed = self.patch(f"/api/users/{uid}", client=client,
                             json={"password": "new-demo-password-9"})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertTrue(changed.json()["sessions_revoked"])
        self.assertEqual(client.get("/api/auth/me").status_code, 401)
        self.assertIsNone(anon.get("/api/auth/config").json()["demo_credentials"])
        self.assertFalse(self.rt.demo_admin)

        # Old demo password no longer works; the new password does.
        self.login(self.new_client(), DEMO_ADMIN_EMAIL, DEMO_ADMIN_PASSWORD, expect=401)
        relog = self.new_client()
        self.login(relog, DEMO_ADMIN_EMAIL, "new-demo-password-9")
        self.assertEqual(relog.get("/api/auth/me").status_code, 200)
        self.assertIsNone(anon.get("/api/auth/config").json()["demo_credentials"])


class ProductionModeApiTests(ApiCase):
    cfg_overrides = {"steward_env": "production", "cookie_secure": True,
                     "demo_seed": False}
    seed_demo = False
    bootstrap_admin = False

    def test_production_has_no_demo_credentials_or_default_admin(self):
        anon = self.new_client()
        config = anon.get("/api/auth/config").json()
        self.assertEqual(config["environment"], "production")
        self.assertTrue(config["requires_login"])
        self.assertIsNone(config["demo_credentials"])
        self.assertNotIn(DEMO_ADMIN_PASSWORD, anon.get("/api/auth/config").text)

        self.login(self.new_client(), DEMO_ADMIN_EMAIL, DEMO_ADMIN_PASSWORD, expect=401)
        self.login(self.new_client(), ADMIN_EMAIL, ADMIN_PASSWORD, expect=401)
        self.assertEqual(anon.get("/api/auth/me").status_code, 401)
        self.assertEqual(anon.get("/api/dashboard/overview").status_code, 401)

        health = anon.get("/api/health").json()
        self.assertTrue(health["ok"])
        self.assertEqual(health["environment"], "production")
        self.assertFalse(self.rt.demo_admin)
        self.assertEqual(auth.count_users(self.rt.db), 0)
        self.assertEqual(self.rt.audit.verify(), (True, None, 0))
        for secret in (DEMO_ADMIN_PASSWORD, SESSION_SECRET,
                       self.cfg.cron_secret, self.cfg.ingest_secret):
            self.assertNotIn(secret, anon.get("/api/health").text)

        # Interactive docs and the OpenAPI schema are not exposed in production.
        for path in ("/api/docs", "/api/openapi.json"):
            resp = anon.get(path)
            self.assertEqual(resp.status_code, 404, path)
            self.assertEqual(resp.json()["error"]["code"], "not_found")


class SpaHostingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        self.cfg = make_config(self.home)
        self.rt = Runtime(self.cfg, clock=lambda: REF, seed_demo=False)
        self.rt.bootstrap()
        self.addCleanup(self.rt.close)

        self.dist = self.home / "dist"
        (self.dist / "assets").mkdir(parents=True)
        self.index_html = ("<!doctype html><html><head><title>Steward</title>"
                           "<script type=\"module\" src=\"/assets/app.js\"></script>"
                           "</head><body><div id=\"root\"></div></body></html>")
        (self.dist / "index.html").write_text(self.index_html, encoding="utf-8")
        (self.dist / "assets" / "app.js").write_text("console.log('steward');",
                                                     encoding="utf-8")
        (self.dist / "assets" / "app.css").write_text("body{color:red}", encoding="utf-8")
        # A secret file outside dist must never be served through traversal attempts.
        (self.home / "outside.txt").write_text("OUTSIDE_SECRET", encoding="utf-8")

        self.app = create_app(self.rt, frontend_dist=self.dist)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def test_root_deep_links_assets_and_headers(self):
        root = self.client.get("/")
        self.assertEqual(root.status_code, 200)
        self.assertEqual(root.headers.get("content-type", "").split(";")[0], "text/html")
        self.assertIn("<div id=\"root\">", root.text)
        self.assertEqual(root.headers.get("content-security-policy", "").count("default-src 'self'"), 1)
        self.assertIn("frame-ancestors 'none'", root.headers.get("content-security-policy", ""))
        self.assertEqual(root.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(root.headers.get("x-frame-options"), "DENY")
        self.assertEqual(root.headers.get("referrer-policy"), "no-referrer")
        self.assertEqual(root.headers.get("cache-control"), "no-cache")

        # Client-side routes fall back to index.html with the same security headers.
        for path in ("/runs", "/runs/abc123", "/reviews/held-1", "/settings/users"):
            deep = self.client.get(path)
            self.assertEqual(deep.status_code, 200, path)
            self.assertIn("<div id=\"root\">", deep.text, path)
            self.assertIn("default-src 'self'", deep.headers.get("content-security-policy", ""))
            self.assertEqual(deep.headers.get("cache-control"), "no-cache")

        direct_index = self.client.get("/index.html")
        self.assertEqual(direct_index.status_code, 200)
        self.assertIn("<div id=\"root\">", direct_index.text)

        # Built assets are served with their real content type and immutable caching.
        js = self.client.get("/assets/app.js")
        self.assertEqual(js.status_code, 200)
        self.assertEqual(js.text, "console.log('steward');")
        self.assertIn("javascript", js.headers.get("content-type", ""))
        self.assertEqual(js.headers.get("cache-control"),
                         "public, max-age=31536000, immutable")
        css = self.client.get("/assets/app.css")
        self.assertEqual(css.status_code, 200)
        self.assertEqual(css.text, "body{color:red}")
        self.assertIn("text/css", css.headers.get("content-type", ""))
        self.assertEqual(css.headers.get("cache-control"),
                         "public, max-age=31536000, immutable")

        # API is still served by the same app.
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json()["ok"])
        self.assertEqual(health.headers.get("cache-control"), "no-store")

    def test_missing_files_and_api_paths_return_json_not_index(self):
        for path in ("/assets/missing.js", "/assets/nope.css", "/favicon.ico",
                     "/missing-file.txt"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 404, path)
            self.assertTrue(resp.headers.get("content-type", "").startswith("application/json"),
                            f"{path}: {resp.headers.get('content-type')}")
            self.assertEqual(resp.json()["error"]["code"], "not_found")
            self.assertNotIn("<div id=\"root\">", resp.text)

        for path in ("/api/does-not-exist", "/api", "/api/v1/nope"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 404, path)
            self.assertTrue(resp.headers.get("content-type", "").startswith("application/json"))
            self.assertEqual(resp.json()["error"]["code"], "not_found")
            self.assertEqual(resp.headers.get("cache-control"), "no-store")
            self.assertNotIn("<div id=\"root\">", resp.text)
            self.assertNotIn("index.html", resp.text)

        # Traversal-ish asset paths never expose files outside dist.
        traversal = self.client.get("/assets/..%2f..%2foutside.txt")
        self.assertNotEqual(traversal.status_code, 200)
        self.assertNotIn("OUTSIDE_SECRET", traversal.text)

    def test_api_docs_available_outside_production(self):
        self.assertEqual(self.client.get("/api/docs").status_code, 200)
        schema = self.client.get("/api/openapi.json")
        self.assertEqual(schema.status_code, 200)
        self.assertIn("/api/health", schema.json()["paths"])

    def test_placeholder_when_frontend_bundle_is_missing(self):
        app = create_app(self.rt, frontend_dist=self.home / "no-such-dist")
        client = TestClient(app)
        self.addCleanup(client.close)
        for path in ("/", "/runs/abc"):
            resp = client.get(path)
            self.assertEqual(resp.status_code, 200, path)
            self.assertIn("frontend bundle was not found", resp.text)
            self.assertIn("/api/health", resp.text)
            self.assertIn("default-src 'self'", resp.headers.get("content-security-policy", ""))
        health = client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json()["ok"])
        api_404 = client.get("/api/nope")
        self.assertEqual(api_404.status_code, 404)
        self.assertEqual(api_404.json()["error"]["code"], "not_found")
        self.assertNotIn("frontend bundle was not found", api_404.text)


if __name__ == "__main__":   # pragma: no cover
    unittest.main()
