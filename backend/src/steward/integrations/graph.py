"""Microsoft Graph adapters: Outlook mail (fetch/send) and Outlook calendar.

Uses OAuth 2.0 tokens stored by ``oauth_store``. The same guarantees as the
sandbox apply: the agent's policy engine authorizes every side effect first.
"""
from __future__ import annotations

import urllib.parse
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from ..config import Config
from ..db.engine import Database
from . import http
from .mailbuild import clean_header, clean_recipient
from .oauth_store import access_token
from .ports import (BusyBlock, CalendarEventData, InboundMail, OutboundMail,
                    ProviderError, SentMail)

GRAPH = "https://graph.microsoft.com/v1.0"
_MAX_PAGES = 5


def _headers(token: str, accept: str = "application/json") -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": accept}


def _dt(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def _query_dt(value: datetime) -> str:
    return urllib.parse.quote(value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                             safe="")


def _parse_dt(value: str | None, tz_name: str | None = None) -> datetime:
    text = (value or "").strip()
    if not text:
        raise ProviderError("Microsoft Graph returned an event without a time")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ProviderError("Microsoft Graph returned an unreadable time") from None
    if parsed.tzinfo is None:
        zone = timezone.utc
        if tz_name and tz_name.upper() not in ("UTC", "ETC/UTC", "GMT"):
            try:
                zone = ZoneInfo(tz_name)
            except Exception:  # noqa: BLE001 - unknown Windows tz names fall back to UTC
                zone = timezone.utc
        parsed = parsed.replace(tzinfo=zone)
    return parsed.astimezone(timezone.utc)


class _GraphBase:
    name = "microsoft"

    def __init__(self, db: Database, cfg: Config, material: str,
                 account: str | None = None) -> None:
        self.db, self.cfg, self.material = db, cfg, material
        self.account = account

    def _token(self) -> str:
        return access_token(self.db, self.cfg, self.material, "microsoft", self.account)

    def _headers(self, accept: str = "application/json") -> dict:
        return _headers(self._token(), accept)


class GraphMailSource(_GraphBase):
    """Reads inbox messages and downloads their MIME source."""

    def fetch(self, limit: int = 20) -> list[InboundMail]:
        limit = max(1, min(100, int(limit)))
        query = urllib.parse.urlencode({
            "$top": limit, "$select": "id,receivedDateTime,internetMessageId",
            "$orderby": "receivedDateTime desc",
        })
        data = http.request_json(
            "GET", f"{GRAPH}/me/mailFolders/inbox/messages?{query}",
            headers=self._headers())
        out: list[InboundMail] = []
        for item in (data.get("value") or [])[:limit]:
            uid = str(item.get("id") or "")
            if not uid:
                continue
            _, raw, _ = http.request(
                "GET", f"{GRAPH}/me/messages/{urllib.parse.quote(uid, safe='')}/$value",
                headers=self._headers("message/rfc822"))
            if not raw.strip():
                continue
            received = _parse_dt(item.get("receivedDateTime"))
            out.append(InboundMail(uid=uid, raw=bytes(raw), received_at=received,
                                   source="microsoft"))
        return out


class GraphMailSender(_GraphBase):
    """Sends an approved reply with ``/me/sendMail``."""

    def send(self, message: OutboundMail) -> SentMail:
        to = clean_recipient(message.to)
        payload = {
            "message": {
                "subject": clean_header(message.subject) or "(no subject)",
                "body": {"contentType": "Text", "content": message.body or ""},
                "toRecipients": [{"emailAddress": {"address": to}}],
            },
            "saveToSentItems": True,
        }
        http.request("POST", f"{GRAPH}/me/sendMail", headers=self._headers(),
                     json_body=payload, expect=(200, 202))
        return SentMail(message_id="", to=to, path="microsoft:sent")


class GraphCalendar(_GraphBase):
    """Reads availability and manages events in the connected Outlook calendar."""

    def list_events(self, start: datetime, end: datetime) -> list[CalendarEventData]:
        if end <= start:
            raise ProviderError("end must be after start")
        url = (f"{GRAPH}/me/calendarView?startDateTime={_query_dt(start)}"
               f"&endDateTime={_query_dt(end)}"
               "&$select=id,subject,start,end,showAs,isAllDay&$orderby=start/dateTime&$top=100")
        out: list[CalendarEventData] = []
        headers = self._headers()
        headers["Prefer"] = 'outlook.timezone="UTC"'
        for _ in range(_MAX_PAGES):
            data = http.request_json("GET", url, headers=headers)
            for item in data.get("value") or []:
                start_raw = (item.get("start") or {})
                end_raw = (item.get("end") or {})
                s = _parse_dt(start_raw.get("dateTime"), start_raw.get("timeZone"))
                e = _parse_dt(end_raw.get("dateTime"), end_raw.get("timeZone"))
                if e <= s:
                    continue
                out.append(CalendarEventData(
                    uid=str(item.get("id") or ""), summary=str(item.get("subject") or ""),
                    start=s, end=e,
                    status=str(item.get("showAs") or "tentative").upper()))
            url = data.get("@odata.nextLink") or ""
            if not url:
                break
        return out

    def free_busy(self, start: datetime, end: datetime) -> list[BusyBlock]:
        return [BusyBlock(e.start, e.end, e.summary) for e in self.list_events(start, end)
                if e.status != "FREE"]

    def create_event(self, event: CalendarEventData) -> CalendarEventData:
        if event.end <= event.start:
            raise ProviderError("event must end after it starts")
        payload = {
            "subject": (event.summary or "")[:300],
            "start": {"dateTime": _dt(event.start), "timeZone": "UTC"},
            "end": {"dateTime": _dt(event.end), "timeZone": "UTC"},
            "showAs": "tentative" if (event.status or "").upper() == "TENTATIVE" else "busy",
        }
        data = http.request_json("POST", f"{GRAPH}/me/events", headers=self._headers(),
                                 json_body=payload, expect=(200, 201))
        return CalendarEventData(
            uid=str(data.get("id") or event.uid), summary=event.summary,
            start=_parse_dt((data.get("start") or {}).get("dateTime"),
                            (data.get("start") or {}).get("timeZone")),
            end=_parse_dt((data.get("end") or {}).get("dateTime"),
                          (data.get("end") or {}).get("timeZone")),
            status=(event.status or "TENTATIVE").upper())

    def update_event(self, uid: str, **changes) -> CalendarEventData:
        allowed = {"summary", "start", "end", "status", "rrule"}
        unknown = set(changes) - allowed
        if unknown:
            raise ProviderError(f"cannot update {sorted(unknown)}")
        if "rrule" in changes and changes["rrule"]:
            raise ProviderError("recurrence updates are not supported by the Graph adapter")
        payload: dict = {}
        if "summary" in changes:
            payload["subject"] = str(changes["summary"] or "")[:300]
        if "start" in changes:
            payload["start"] = {"dateTime": _dt(changes["start"]), "timeZone": "UTC"}
        if "end" in changes:
            payload["end"] = {"dateTime": _dt(changes["end"]), "timeZone": "UTC"}
        if "status" in changes:
            payload["showAs"] = ("tentative" if str(changes["status"]).upper() == "TENTATIVE"
                                 else "busy")
        if not payload:
            raise ProviderError("nothing to update")
        data = http.request_json(
            "PATCH", f"{GRAPH}/me/events/{urllib.parse.quote(uid, safe='')}",
            headers=self._headers(), json_body=payload, expect=(200,))
        start_raw, end_raw = data.get("start") or {}, data.get("end") or {}
        return CalendarEventData(
            uid=str(data.get("id") or uid), summary=str(data.get("subject") or ""),
            start=_parse_dt(start_raw.get("dateTime"), start_raw.get("timeZone")),
            end=_parse_dt(end_raw.get("dateTime"), end_raw.get("timeZone")),
            status=str(data.get("showAs") or "tentative").upper())

    def delete_event(self, uid: str) -> bool:
        try:
            http.request("DELETE", f"{GRAPH}/me/events/{urllib.parse.quote(uid, safe='')}",
                         headers=self._headers(), expect=(200, 204))
            return True
        except ProviderError as exc:
            if "HTTP 404" in str(exc) or "HTTP 410" in str(exc):
                return False
            raise


__all__ = ["GraphMailSource", "GraphMailSender", "GraphCalendar"]
