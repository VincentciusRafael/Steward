"""HTTP tests for the internal cron, ingest and queue endpoints."""
from __future__ import annotations

import base64
import unittest
from datetime import datetime, timedelta, timezone

from api_helpers import (ADMIN_EMAIL, CRON_SECRET, CSRF_HEADER, INGEST_SECRET, ApiCase,
                         eml)

from steward.db.models import AgentRun

MILA = "mila@quillfeather.example.com"


class InternalIngestApiTests(ApiCase):
    def setUp(self):
        super().setUp()
        self.add_contact(MILA, "Mila Vantongeren")

    def test_ingest_requires_ingest_secret_and_is_csrf_exempt(self):
        anon = self.new_client()
        raw = eml(mid="<internal-auth@quillfeather.example.com>")
        url = "/api/internal/ingest"

        # No CSRF header is needed on /api/internal/*; auth is via shared secret.
        missing = anon.post(url, content=raw.encode(), headers={
            "Content-Type": "message/rfc822"})
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(missing.json()["error"]["code"], "unauthorized")
        self.assertEqual(missing.headers.get("cache-control"), "no-store")

        wrong_bearer = anon.post(url, content=raw.encode(), headers={
            "Authorization": "Bearer definitely-wrong-secret",
            "Content-Type": "message/rfc822"})
        self.assertEqual(wrong_bearer.status_code, 401)
        self.assertEqual(wrong_bearer.json()["error"]["code"], "unauthorized")

        # CRON_SECRET authenticates cron/queue, not ingest.
        cron_bearer = anon.post(url, content=raw.encode(), headers={
            "Authorization": f"Bearer {CRON_SECRET}",
            "Content-Type": "message/rfc822"})
        self.assertEqual(cron_bearer.status_code, 401)
        cron_header = anon.post(url, content=raw.encode(), headers={
            "x-cron-secret": CRON_SECRET, "Content-Type": "message/rfc822"})
        self.assertEqual(cron_header.status_code, 401)

        # None of the rejected calls ingested anything or required a dashboard session.
        self.assertEqual(anon.get("/api/inbox").status_code, 401)
        admin_inbox = self.get("/api/inbox").json()
        self.assertEqual(admin_inbox["total"], 0)
        self.assertEqual(self.get("/api/runs").json()["total"], 0)

    def test_raw_ingest_processes_inline_dedups_and_audits(self):
        anon = self.new_client()
        raw = eml(mid="<internal-raw@quillfeather.example.com>")
        url = "/api/internal/ingest"

        created = anon.post(url, params={"filename": "inbox/hook mail.eml"},
                            content=raw.encode(), headers={
                                "Authorization": f"Bearer {INGEST_SECRET}",
                                "Content-Type": "message/rfc822"})
        self.assertEqual(created.status_code, 201, created.text)
        body = created.json()
        self.assertEqual(set(body), {"id", "duplicate", "inbound", "job", "result"})
        self.assertFalse(body["duplicate"])
        self.assertIsNone(body["result"])     # queued job runs inline; see job.result
        inbound = body["inbound"]
        self.assertEqual(inbound["filename"], "hook_mail.eml")
        self.assertEqual(inbound["status"], "processed")
        self.assertEqual(inbound["outcome"], "booked")
        self.assertEqual(inbound["message_id"], "<internal-raw@quillfeather.example.com>")
        job = body["job"]
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["attempts"], 1)
        self.assertEqual(job["result"]["outcome"], "booked")
        self.assertEqual(job["idempotency_key"], f"process-email:{body['id']}")

        # Duplicate Message-ID: 200 with duplicate=true and no new job/run.
        alt_header = eml(mid="<internal-raw@quillfeather.example.com>")
        dup = anon.post(url, params={"filename": "again.eml"}, content=alt_header.encode(),
                        headers={"x-ingest-secret": INGEST_SECRET,
                                 "Content-Type": "message/rfc822"})
        self.assertEqual(dup.status_code, 200, dup.text)
        dup_body = dup.json()
        self.assertTrue(dup_body["duplicate"])
        self.assertEqual(dup_body["id"], body["id"])
        self.assertIsNone(dup_body["job"])
        self.assertIsNone(dup_body["result"])
        self.assertEqual(self.get("/api/inbox").json()["total"], 1)
        self.assertEqual(self.get("/api/runs").json()["total"], 1)

        controls = [e["data"] for e in
                    self.get("/api/audit?type=control&limit=200").json()["items"]]
        ingests = [c for c in controls if c.get("action") == "internal_ingest"]
        self.assertEqual(len(ingests), 1)    # duplicates are not re-audited
        self.assertEqual(ingests[0]["by"], "ingest-endpoint")
        self.assertEqual(ingests[0]["inbound_id"], body["id"])
        self.assertEqual(ingests[0]["filename"], "hook_mail.eml")
        self.assertNotIn(INGEST_SECRET, str(controls))
        self.assertTrue(self.get("/api/audit/verify").json()["ok"])

    def test_json_ingest_alternate_secret_and_process_now(self):
        anon = self.new_client()
        url = "/api/internal/ingest"

        raw = eml(mid="<internal-json-now@quillfeather.example.com>")
        now_resp = anon.post(url, json={
            "content": raw, "filename": "../json now.eml", "process_now": True,
        }, headers={"x-steward-secret": INGEST_SECRET})
        self.assertEqual(now_resp.status_code, 201, now_resp.text)
        body = now_resp.json()
        self.assertIsNone(body["job"])
        self.assertFalse(body["duplicate"])
        self.assertEqual(body["result"]["outcome"], "booked")
        self.assertEqual(body["inbound"]["filename"], "json_now.eml")
        self.assertEqual(body["inbound"]["status"], "processed")
        self.assertEqual(body["result"]["run_id"], body["inbound"]["run_id"])

        raw_b64 = eml(mid="<internal-json-b64@quillfeather.example.com>")
        b64 = base64.b64encode(raw_b64.encode("utf-8")).decode("ascii")
        b64_resp = anon.post(url, json={
            "content_base64": b64, "filename": "b64.eml",
        }, headers={"x-ingest-secret": INGEST_SECRET})
        self.assertEqual(b64_resp.status_code, 201, b64_resp.text)
        b64_body = b64_resp.json()
        self.assertIsNone(b64_body["result"])
        self.assertEqual(b64_body["job"]["status"], "completed")
        self.assertEqual(b64_body["job"]["result"]["outcome"], "booked")
        self.assertEqual(b64_body["inbound"]["filename"], "b64.eml")
        self.assertEqual(self.get("/api/runs").json()["total"], 2)

        controls = [e["data"] for e in
                    self.get("/api/audit?type=control&limit=200").json()["items"]]
        self.assertEqual(sum(c.get("action") == "internal_ingest" for c in controls), 2)

    def test_json_ingest_validation_empty_body_and_secret_non_echo(self):
        anon = self.new_client()
        url = "/api/internal/ingest"
        auth = {"Authorization": f"Bearer {INGEST_SECRET}"}

        bad_json = anon.post(url, content=b"{not json SECRET_MARKER",
                             headers={**auth, "Content-Type": "application/json"})
        self.assertEqual(bad_json.status_code, 422)
        self.assertEqual(bad_json.json()["error"]["code"], "invalid_json")
        self.assertNotIn("SECRET_MARKER", bad_json.text)

        missing_content = anon.post(url, json={"filename": "x.eml"},
                                    headers=auth)
        self.assertEqual(missing_content.status_code, 422)
        self.assertEqual(missing_content.json()["error"]["code"], "validation_error")
        details = missing_content.json()["error"]["details"]
        self.assertTrue(details)
        self.assertEqual(set(details[0]), {"loc", "msg", "type"})

        both = anon.post(url, json={"content": "SECRET_BODY_MARKER",
                                    "content_base64": "U0VDUkVU"},
                         headers=auth)
        self.assertEqual(both.status_code, 422)
        self.assertEqual(both.json()["error"]["code"], "validation_error")
        self.assertNotIn("SECRET_BODY_MARKER", both.text)
        self.assertNotIn("U0VDUkVU", both.text)

        extra = anon.post(url, json={"content": "hello", "surprise": "SECRET_EXTRA"},
                          headers=auth)
        self.assertEqual(extra.status_code, 422)
        self.assertNotIn("SECRET_EXTRA", extra.text)

        blank = anon.post(url, json={"content": "   \n"}, headers=auth)
        self.assertEqual(blank.status_code, 422)
        self.assertEqual(blank.json()["error"]["code"], "empty_content")

        bad_b64 = anon.post(url, json={"content_base64": "!!!not-base64!!!"}, headers=auth)
        self.assertEqual(bad_b64.status_code, 422)
        self.assertEqual(bad_b64.json()["error"]["code"], "invalid_base64")

        empty_raw = anon.post(url, content=b"   \n", headers={
            **auth, "Content-Type": "message/rfc822"})
        self.assertEqual(empty_raw.status_code, 422)
        self.assertEqual(empty_raw.json()["error"]["code"], "empty_content")

        self.assertEqual(self.get("/api/inbox").json()["total"], 0)


class InternalCronApiTests(ApiCase):
    cfg_overrides = {"inline_jobs": False}

    def setUp(self):
        super().setUp()
        self.add_contact(MILA, "Mila Vantongeren")

    def _queued_ingest(self, mid: str) -> dict:
        resp = self.post("/api/inbox/ingest", json={
            "content": eml(mid=mid), "filename": "queued.eml"})
        self.assertEqual(resp.status_code, 201, resp.text)
        body = resp.json()
        self.assertEqual(body["inbound"]["status"], "queued")
        self.assertEqual(body["job"]["status"], "pending")
        return body

    def test_cron_auth_drains_jobs_and_marks_stale_runs(self):
        created = self._queued_ingest("<internal-cron-1@quillfeather.example.com>")
        anon = self.new_client()

        for headers, method in (
            ({}, "get"),
            ({"Authorization": "Bearer wrong-secret-value"}, "get"),
            ({"Authorization": f"Bearer {INGEST_SECRET}"}, "get"),
            ({"x-cron-secret": "wrong"}, "post"),
        ):
            resp = getattr(anon, method)("/api/internal/cron", headers=headers)
            self.assertEqual(resp.status_code, 401, f"{method} {headers}")
            self.assertEqual(resp.json()["error"]["code"], "unauthorized")

        # GET with x-cron-secret (CSRF exempt) drains the pending job.
        tick = anon.get("/api/internal/cron", headers={"x-cron-secret": CRON_SECRET})
        self.assertEqual(tick.status_code, 200, tick.text)
        data = tick.json()
        self.assertEqual(set(data), {"ok", "mail_sync", "tick", "queue",
                                     "stale_runs_failed", "time"})
        self.assertTrue(data["ok"])
        self.assertEqual(data["mail_sync"]["provider"], "sandbox")
        self.assertEqual(data["stale_runs_failed"], 0)
        self.assertTrue(data["time"])
        inner = data["tick"]
        self.assertEqual(inner["mode"], "local")
        self.assertEqual(inner["count"], 1)
        self.assertEqual(inner["processed"][0]["status"], "completed")
        self.assertEqual(inner["processed"][0]["result"]["outcome"], "booked")
        self.assertEqual(inner["queue"], data["queue"])
        self.assertEqual(data["queue"]["completed"], 1)
        self.assertEqual(data["queue"]["pending"], 0)

        job = self.rt.queue.get(created["job"]["id"])
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["attempts"], 1)
        inbox = self.get(f"/api/inbox/{created['id']}").json()
        self.assertEqual(inbox["message"]["status"], "processed")
        self.assertEqual(inbox["message"]["outcome"], "booked")

        # Simulate a run abandoned by a crashed worker; the next POST marks it failed.
        old = datetime.now(timezone.utc) - timedelta(hours=2)
        with self.rt.db.write_lock, self.rt.db.session() as s:
            s.add(AgentRun(run_id="abandoned-run", file="x.eml", status="running",
                           outcome="running", started_at=old))
        post = anon.post("/api/internal/cron",
                         headers={"Authorization": f"Bearer {CRON_SECRET}"})
        self.assertEqual(post.status_code, 200, post.text)
        second = post.json()
        self.assertEqual(second["tick"]["count"], 0)
        self.assertEqual(second["stale_runs_failed"], 1)
        with self.rt.db.session() as s:
            row = s.get(AgentRun, "abandoned-run")
            self.assertEqual(row.status, "failed")
            self.assertEqual(row.outcome, "failed")
            self.assertIn("abandoned", row.error)
            self.assertIsNotNone(row.finished_at)

    def test_internal_queue_executes_defers_retries_and_unknown(self):
        anon = self.new_client()

        # Auth: missing/wrong secret rejected; CSRF not required.
        queued = self._queued_ingest("<internal-q-1@quillfeather.example.com>")
        job_id = queued["job"]["id"]
        missing = anon.post("/api/internal/queue", json={"job_id": job_id})
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(missing.json()["error"]["code"], "unauthorized")
        wrong = anon.post("/api/internal/queue", json={"job_id": job_id},
                          headers={"Authorization": "Bearer nope"})
        self.assertEqual(wrong.status_code, 401)

        # Accepted via STEWARD_INGEST_SECRET as well as CRON_SECRET.
        done = anon.post("/api/internal/queue", json={"job_id": job_id},
                         headers={"x-ingest-secret": INGEST_SECRET})
        self.assertEqual(done.status_code, 200, done.text)
        data = done.json()
        self.assertEqual(set(data), {"ok", "result", "job"})
        self.assertEqual(data["result"]["job_id"], job_id)
        self.assertEqual(data["result"]["status"], "completed")
        self.assertEqual(data["result"]["result"]["outcome"], "booked")
        self.assertEqual(data["job"]["status"], "completed")
        self.assertEqual(data["job"]["attempts"], 1)
        self.assertEqual(data["job"]["result"]["outcome"], "booked")
        inbox = self.get(f"/api/inbox/{queued['id']}").json()
        self.assertEqual(inbox["message"]["status"], "processed")
        self.assertEqual(inbox["message"]["outcome"], "booked")
        self.assertEqual(self.get("/api/runs").json()["total"], 1)

        # Re-delivery of a completed job is a safe skip.
        again = anon.post("/api/internal/queue", json={"job_id": job_id},
                          headers={"x-cron-secret": CRON_SECRET})
        self.assertEqual(again.status_code, 200, again.text)
        self.assertTrue(again.json()["result"]["skip"])
        self.assertEqual(again.json()["job"]["status"], "completed")
        self.assertEqual(self.get("/api/runs").json()["total"], 1)

        # Unknown ids and invalid payloads.
        unknown = anon.post("/api/internal/queue", json={"job_id": "does-not-exist"},
                            headers={"x-cron-secret": CRON_SECRET})
        self.assertEqual(unknown.status_code, 404)
        self.assertEqual(unknown.json()["error"]["code"], "job_not_found")
        blank = anon.post("/api/internal/queue", json={"job_id": ""},
                          headers={"x-cron-secret": CRON_SECRET})
        self.assertEqual(blank.status_code, 422)
        self.assertEqual(blank.json()["error"]["code"], "validation_error")
        extra = anon.post("/api/internal/queue",
                          json={"job_id": job_id, "unexpected": True},
                          headers={"x-cron-secret": CRON_SECRET})
        self.assertEqual(extra.status_code, 422)

        # While paused, a delivery is deferred (202) without burning an attempt.
        second = self._queued_ingest("<internal-q-2@quillfeather.example.com>")
        self.assertEqual(self.post("/api/agent/stop").json()["status"], "paused")
        deferred = anon.post("/api/internal/queue", json={"job_id": second["job"]["id"]},
                             headers={"Authorization": f"Bearer {CRON_SECRET}"})
        self.assertEqual(deferred.status_code, 202, deferred.text)
        d = deferred.json()
        self.assertTrue(d["deferred"])
        self.assertTrue(d["result"]["deferred"])
        self.assertGreater(d["retry_after"], 0)
        self.assertLessEqual(d["retry_after"], 15.0)
        self.assertEqual(d["job"]["status"], "pending")
        self.assertEqual(d["job"]["attempts"], 0)
        self.assertEqual(self.get("/api/runs").json()["total"], 1)
        self.assertEqual(self.get(f"/api/inbox/{second['id']}").json()["message"]["status"],
                         "queued")

        # Resuming the agent kicks the deferred job to completion.
        resumed = self.post("/api/agent/resume")
        self.assertEqual(resumed.status_code, 200, resumed.text)
        self.assertEqual(resumed.json()["status"], "running")
        finished = self.rt.queue.get(second["job"]["id"])
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["attempts"], 1)
        self.assertEqual(finished["result"]["outcome"], "booked")
        self.assertEqual(self.get(f"/api/inbox/{second['id']}").json()["message"]["status"],
                         "processed")
        self.assertEqual(self.get("/api/runs").json()["total"], 2)

        # A pending job with a future run_after is not due yet: 202 with retry advice.
        future = self.rt.queue.enqueue("process_email", {"inbound_id": "x"},
                                       idempotency_key="future-internal-queue",
                                       delay_seconds=60)
        not_due = anon.post("/api/internal/queue", json={"job_id": future["id"]},
                            headers={"x-cron-secret": CRON_SECRET})
        self.assertEqual(not_due.status_code, 202, not_due.text)
        nd = not_due.json()
        self.assertTrue(nd["deferred"])
        self.assertGreater(nd["retry_after"], 0)
        self.assertLessEqual(nd["retry_after"], 60.0)
        self.assertEqual(nd["job"]["status"], "pending")
        self.assertEqual(nd["job"]["attempts"], 0)
        self.assertIsNone(nd["job"]["started_at"])


class InternalNotConfiguredApiTests(ApiCase):
    cfg_overrides = {"cron_secret": "", "ingest_secret": ""}

    def test_missing_internal_secrets_return_503(self):
        anon = self.new_client()
        raw = eml(mid="<internal-unconfigured@quillfeather.example.com>")
        cases = [
            anon.get("/api/internal/cron"),
            anon.post("/api/internal/cron", headers={"Authorization": "Bearer anything"}),
            anon.post("/api/internal/ingest", content=raw.encode(),
                      headers={"Content-Type": "message/rfc822"}),
            anon.post("/api/internal/queue", json={"job_id": "whatever"},
                      headers={"x-cron-secret": "anything"}),
        ]
        for resp in cases:
            self.assertEqual(resp.status_code, 503, resp.text)
            self.assertEqual(resp.json()["error"]["code"], "not_configured")
            self.assertNotIn("anything", resp.text)
        # Dashboard session and health remain available.
        self.assertTrue(self.get("/api/health").json()["ok"])
        self.assertEqual(self.get("/api/auth/me").status_code, 200)


if __name__ == "__main__":   # pragma: no cover
    unittest.main()
