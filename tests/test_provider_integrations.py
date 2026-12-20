"""OAuth, token storage, provider adapters and integration API tests (no network)."""
from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "backend" / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from steward.config import Config  # noqa: E402
from steward.db.engine import Database  # noqa: E402
from steward.integrations import http, oauth, oauth_store  # noqa: E402
from steward.integrations.crypto import decrypt_token, encrypt_token  # noqa: E402
from steward.integrations.gmail import GmailMailSender, GmailMailSource  # noqa: E402
from steward.integrations.google_calendar import GoogleCalendar  # noqa: E402
from steward.integrations.graph import (GraphCalendar, GraphMailSender,  # noqa: E402
                                       GraphMailSource)
from steward.integrations.ports import (CalendarEventData, OutboundMail,  # noqa: E402
                                       ProviderError)
from steward.integrations.sync import pull_mail  # noqa: E402
from steward.runtime import Runtime  # noqa: E402
from api_helpers import ApiCase  # noqa: E402

KEY = "test-token-encryption-key-0123456789"
REF = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, status: int, body: bytes | str = b"", headers=None) -> None:
        self.status = status
        self._body = body.encode("utf-8") if isinstance(body, str) else body
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._body

    def close(self) -> None:
        pass


class FakeOpener:
    """Matches requests by method + URL substring and returns scripted responses."""

    def __init__(self, *responses: dict) -> None:
        self.responses = list(responses)
        self.requests: list = []

    def __call__(self, req, timeout=None):  # noqa: ARG002 - mirrors urlopen
        self.requests.append(req)
        method, url = req.get_method(), req.full_url
        for index, item in enumerate(self.responses):
            if item.get("method", method) != method or item["match"] not in url:
                continue
            self.responses.pop(index)
            body = item.get("body", b"")
            if item.get("error"):
                raw = body.encode("utf-8") if isinstance(body, str) else body
                raise urllib.error.HTTPError(url, item.get("status", 400), "error",
                                            {}, io.BytesIO(raw))
            return FakeResponse(item.get("status", 200), body, item.get("headers"))
        raise AssertionError(f"unexpected request: {method} {url}")


class ProviderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database("sqlite://")
        self.addCleanup(self.db.dispose)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cfg = Config(home=Path(self._tmp.name), owner_address="owner@example.test",
                          google_client_id="google-client", google_client_secret="google-secret",
                          microsoft_client_id="ms-client", microsoft_client_secret="ms-secret",
                          session_secret="session-secret-for-tests-123456")

    def connect(self, provider: str = "google", *, access: str = "access-1",
                refresh: str = "refresh-1", expires_in: int = 3600,
                now: datetime | None = None) -> None:
        oauth_store.save_credential(
            self.db, KEY, provider=provider, account_email="me@example.com",
            tokens={"access_token": access, "refresh_token": refresh,
                    "expires_in": expires_in, "scope": "mail calendar"},
            actor="admin@example.com", now=now)

    def opener(self, *responses: dict) -> FakeOpener:
        fake = FakeOpener(*responses)
        patcher = patch.object(http, "urlopen", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake


class CryptoAndStateTests(ProviderTest):
    def test_tokens_round_trip_and_never_store_plaintext(self):
        stored = encrypt_token("ya29.secret-token", KEY)
        self.assertNotIn("ya29.secret-token", stored)
        self.assertEqual(decrypt_token(stored, KEY), "ya29.secret-token")
        self.assertEqual(encrypt_token("", KEY), "")
        self.assertEqual(decrypt_token("", KEY), "")

    def test_tampered_or_wrong_key_tokens_fail_closed(self):
        stored = encrypt_token("ya29.secret-token", KEY)
        version, nonce, ciphertext = stored.split(":")
        flipped = ciphertext[:-2] + ("AA" if ciphertext[-2:] != "AA" else "BB")
        with self.assertRaises(ProviderError):
            decrypt_token(f"{version}:{nonce}:{flipped}", KEY)
        with self.assertRaises(ProviderError):
            decrypt_token(stored, "a-completely-different-key-123")

    def test_state_is_signed_scoped_and_expires(self):
        state = oauth.make_state("secret-0123456789", "gmail", next_path="/runs")
        parsed = oauth.parse_state("secret-0123456789", state)
        self.assertEqual(parsed, {"provider": "google", "next": "/runs"})
        with self.assertRaises(ProviderError):
            oauth.parse_state("different-secret-1234", state)
        expired = oauth.make_state("secret-0123456789", "google", now=1000, ttl=60)
        with self.assertRaises(ProviderError):
            oauth.parse_state("secret-0123456789", expired, now=2000)
        unsafe = oauth.make_state("secret-0123456789", "google", next_path="//evil.test")
        self.assertEqual(oauth.parse_state("secret-0123456789", unsafe)["next"], "/settings")

    def test_authorization_url_contains_no_secret_and_offline_access(self):
        url = oauth.authorization_url(self.cfg, "google", "https://app.test/cb", "state-1")
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        self.assertEqual(query["client_id"], ["google-client"])
        self.assertEqual(query["state"], ["state-1"])
        self.assertEqual(query["access_type"], ["offline"])
        self.assertNotIn("google-secret", url)
        self.assertIn("gmail.send", query["scope"][0])


class TokenLifecycleTests(ProviderTest):
    def test_expired_access_token_is_refreshed_and_persisted(self):
        self.connect(now=datetime(2020, 1, 1, tzinfo=timezone.utc))
        self.opener({"match": "oauth2.googleapis.com/token", "method": "POST",
                     "body": json.dumps({"access_token": "new-access",
                                         "expires_in": 3600})})
        token = oauth_store.access_token(self.db, self.cfg, KEY, "google")
        self.assertEqual(token, "new-access")
        row = oauth_store.get_credential(self.db, "google")
        self.assertEqual(decrypt_token(row.encrypted_access_token, KEY), "new-access")
        self.assertEqual(decrypt_token(row.encrypted_refresh_token, KEY), "refresh-1")

    def test_revoked_refresh_marks_the_connection_and_raises(self):
        self.connect(now=datetime(2020, 1, 1, tzinfo=timezone.utc))
        self.opener({"match": "oauth2.googleapis.com/token", "method": "POST",
                     "error": True, "status": 400,
                     "body": json.dumps({"error": "invalid_grant"})})
        with self.assertRaises(ProviderError) as ctx:
            oauth_store.access_token(self.db, self.cfg, KEY, "google")
        self.assertIn("revoked", str(ctx.exception).lower())
        self.assertEqual(oauth_store.get_credential(self.db, "google").status, "error")

    def test_not_connected_is_an_explicit_error(self):
        with self.assertRaises(ProviderError):
            oauth_store.access_token(self.db, self.cfg, KEY, "microsoft")

    def test_serialized_credentials_never_include_tokens(self):
        self.connect()
        payload = json.dumps(oauth_store.serialize_credential(
            oauth_store.get_credential(self.db, "google")))
        self.assertNotIn("access-1", payload)
        self.assertNotIn("refresh-1", payload)
        self.assertNotIn("encrypted", payload)


class GmailAdapterTests(ProviderTest):
    def test_fetch_downloads_raw_messages(self):
        self.connect()
        raw = b"From: a@b.test\r\nSubject: One\r\nMessage-ID: <m1@x>\r\n\r\nhello"
        encoded = base64.urlsafe_b64encode(raw).decode()
        self.opener(
            {"match": "/messages?maxResults=2", "method": "GET",
             "body": json.dumps({"messages": [{"id": "m1"}]})},
            {"match": "/messages/m1?format=raw", "method": "GET",
             "body": json.dumps({"raw": encoded, "internalDate": "1700000000000"})},
        )
        got = GmailMailSource(self.db, self.cfg, KEY).fetch(2)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].uid, "m1")
        self.assertEqual(got[0].raw, raw)
        self.assertEqual(got[0].received_at.tzinfo, timezone.utc)

    def test_send_posts_the_encoded_reply(self):
        self.connect()
        fake = self.opener({"match": "/messages/send", "method": "POST",
                            "body": json.dumps({"id": "sent-1"})})
        sent = GmailMailSender(self.db, self.cfg, KEY).send(OutboundMail(
            to="mila@example.test", subject="Re: Sync", body="Tuesday works.",
            in_reply_to="<m@x>"))
        self.assertEqual(sent.path, "gmail:sent-1")
        body = json.loads(fake.requests[0].data.decode())
        decoded = base64.urlsafe_b64decode(body["raw"] + "===").decode()
        self.assertIn("To: mila@example.test", decoded)
        self.assertIn("In-Reply-To: <m@x>", decoded)

    def test_send_rejects_header_injection_before_any_request(self):
        self.connect()
        self.opener()
        with self.assertRaises(ProviderError):
            GmailMailSender(self.db, self.cfg, KEY).send(OutboundMail(
                to="a@b.test\nBcc: c@d.test", subject="s", body="b"))


class GraphAdapterTests(ProviderTest):
    def test_fetch_and_send(self):
        self.connect("microsoft", access="ms-access", refresh="ms-refresh")
        raw = b"From: c@d.test\r\nSubject: Graph\r\n\r\nbody"
        self.opener(
            {"match": "/mailFolders/inbox/messages", "method": "GET",
             "body": json.dumps({"value": [{"id": "g1",
                                           "receivedDateTime": "2026-01-02T03:04:05Z"}]})},
            {"match": "/messages/g1/$value", "method": "GET", "body": raw},
            {"match": "/sendMail", "method": "POST", "status": 202},
        )
        got = GraphMailSource(self.db, self.cfg, KEY).fetch(5)
        self.assertEqual(got[0].raw, raw)
        sent = GraphMailSender(self.db, self.cfg, KEY).send(OutboundMail(
            to="mila@example.test", subject="Re: Sync", body="ok"))
        self.assertEqual(sent.to, "mila@example.test")

    def test_calendar_create_list_update_delete(self):
        self.connect("microsoft", access="ms-access", refresh="ms-refresh")
        event = {"id": "g1", "subject": "Sync",
                 "start": {"dateTime": "2026-11-27T12:00:00", "timeZone": "UTC"},
                 "end": {"dateTime": "2026-11-27T13:00:00", "timeZone": "UTC"},
                 "showAs": "tentative"}
        self.opener(
            {"match": "/me/events", "method": "POST", "body": json.dumps(event)},
            {"match": "/calendarView", "method": "GET",
             "body": json.dumps({"value": [event]})},
            {"match": "/me/events/g1", "method": "PATCH",
             "body": json.dumps({**event, "subject": "Moved"})},
            {"match": "/me/events/g1", "method": "DELETE", "status": 204},
        )
        cal = GraphCalendar(self.db, self.cfg, KEY)
        created = cal.create_event(CalendarEventData(
            uid="", summary="Sync", start=REF, end=REF + timedelta(hours=1)))
        self.assertEqual(created.uid, "g1")
        listed = cal.list_events(REF - timedelta(hours=1), REF + timedelta(hours=2))
        self.assertEqual([e.uid for e in listed], ["g1"])
        self.assertEqual(cal.update_event("g1", summary="Moved").summary, "Moved")
        self.assertTrue(cal.delete_event("g1"))


class GoogleCalendarTests(ProviderTest):
    def test_availability_and_event_crud(self):
        self.connect()
        event = {"id": "e1", "summary": "Sync", "status": "tentative",
                 "start": {"dateTime": "2026-11-27T12:00:00Z"},
                 "end": {"dateTime": "2026-11-27T13:00:00Z"}}
        self.opener(
            {"match": "timeMin=", "method": "GET", "body": json.dumps({"items": [event]})},
            {"match": "/freeBusy", "method": "POST",
             "body": json.dumps({"calendars": {"primary": {"busy": [
                 {"start": "2026-11-27T12:00:00Z", "end": "2026-11-27T13:00:00Z"}]}}})},
            {"match": "/calendars/primary/events", "method": "POST",
             "body": json.dumps(event)},
            {"match": "/calendars/primary/events/e1", "method": "GET",
             "body": json.dumps(event)},
            {"match": "/calendars/primary/events/e1", "method": "PATCH",
             "body": json.dumps({**event, "summary": "Moved"})},
            {"match": "/calendars/primary/events/e1", "method": "DELETE", "status": 204},
        )
        cal = GoogleCalendar(self.db, self.cfg, KEY)
        listed = cal.list_events(REF - timedelta(hours=1), REF + timedelta(hours=2))
        self.assertEqual([e.uid for e in listed], ["e1"])
        self.assertEqual(len(cal.free_busy(REF - timedelta(hours=1),
                                          REF + timedelta(hours=2))), 1)
        created = cal.create_event(CalendarEventData(
            uid="", summary="Sync", start=REF, end=REF + timedelta(hours=1)))
        self.assertEqual(created.uid, "e1")
        self.assertEqual(cal.update_event("e1", summary="Moved").summary, "Moved")
        self.assertTrue(cal.delete_event("e1"))


class MailSyncTests(ProviderTest):
    def test_pull_mail_ingests_once_and_dedupes_on_the_next_sync(self):
        self.cfg = Config(home=Path(self._tmp.name), database_url="sqlite://",
                          demo_seed=False, inline_jobs=False)
        self.cfg.inbox.mkdir(parents=True)
        (self.cfg.inbox / "one.eml").write_bytes(
            b"From: a@b.test\r\nTo: owner@example.test\r\nSubject: Hello\r\n"
            b"Message-ID: <sync-1@example.test>\r\n\r\nbody")
        rt = Runtime(self.cfg, seed_demo=False)
        self.addCleanup(rt.close)
        first = pull_mail(rt)
        self.assertEqual((first["fetched"], first["ingested"], first["duplicates"]),
                         (1, 1, 0))
        second = pull_mail(rt)
        self.assertEqual((second["fetched"], second["ingested"], second["duplicates"]),
                         (1, 0, 1))


class IntegrationApiTests(ApiCase):
    cfg_overrides = {"google_client_id": "google-client",
                     "google_client_secret": "google-secret"}

    def test_status_hides_tokens_and_connect_builds_a_signed_url(self):
        resp = self.get("/api/integrations")
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertTrue(body["providers"][0]["configured"])
        self.assertNotIn("access_token", resp.text)
        self.assertNotIn("google-secret", resp.text)

        resp = self.post("/api/integrations/google/connect?next=/settings")
        self.assertEqual(resp.status_code, 200, resp.text)
        url = resp.json()["authorization_url"]
        self.assertIn("accounts.google.com", url)
        state = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]
        self.assertEqual(oauth.parse_state(self.rt.session_secret, state)["provider"], "google")

    def test_callback_stores_the_connection_and_disconnect_removes_it(self):
        state = oauth.make_state(self.rt.session_secret, "google")
        with patch("steward.integrations.oauth.exchange_code",
                   return_value={"access_token": "a-1", "refresh_token": "r-1",
                                 "expires_in": 3600}), \
             patch("steward.integrations.oauth.fetch_account_email",
                   return_value="owner@example.test"):
            resp = self.get(f"/api/integrations/oauth/callback?code=abc&state={state}",
                            follow_redirects=False)
        self.assertEqual(resp.status_code, 302, resp.text)
        self.assertIn("integration=connected", resp.headers["location"])
        status = self.get("/api/integrations").json()
        self.assertTrue(status["providers"][0]["connected"])
        self.assertEqual(status["providers"][0]["accounts"][0]["account_email"],
                         "owner@example.test")

        resp = self.post("/api/integrations/google/disconnect")
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.json()["disconnected"], 1)
        self.assertFalse(self.get("/api/integrations").json()["providers"][0]["connected"])

    def test_callback_rejects_a_forged_state(self):
        resp = self.get("/api/integrations/oauth/callback?code=abc&state=forged.sig",
                        follow_redirects=False)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"]["code"], "invalid_oauth_state")

    def test_connect_requires_configured_credentials(self):
        self.cfg = Config(home=self.home, database_url=self.rt.cfg.database_url,
                          session_secret=self.rt.session_secret, demo_seed=False)
        from steward.runtime import Runtime
        from steward.api.app import create_app
        from fastapi.testclient import TestClient
        rt = Runtime(self.cfg, seed_demo=False)
        self.addCleanup(rt.close)
        rt.bootstrap()
        app = create_app(rt)
        client = TestClient(app)
        self.addCleanup(client.close)
        self.login(client)
        resp = client.post("/api/integrations/google/connect",
                           headers={"X-Steward-CSRF": "1"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error"]["code"], "integration_not_configured")


if __name__ == "__main__":
    unittest.main()
