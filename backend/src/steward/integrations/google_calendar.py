"""Google Calendar adapter (OAuth 2.0): availability and event CRUD.

Free/busy is read from the provider so the agent never double-books a slot that
only exists in the external calendar. Every call is still gated by the policy
engine and the human review workflow.
"""
from __future__ import annotations

import urllib.parse
from datetime import datetime, time, timezone

from ..config import Config
from ..db.engine import Database
from . import http
from .oauth_store import access_token
from .ports import BusyBlock, CalendarEventData, ProviderError

CAL = "https://www.googleapis.com/calendar/v3"
_MAX_PAGES = 5


def _parse(value: str | None) -> datetime:
    text = (value or "").strip()
    if not text:
        raise ProviderError("Google Calendar returned an event without a time")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ProviderError("Google Calendar returned an unreadable time") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _event_time(block: dict) -> datetime:
    if block.get("dateTime"):
        return _parse(block["dateTime"])
    if block.get("date"):
        return datetime.combine(datetime.fromisoformat(block["date"]).date(),
                                time.min, tzinfo=timezone.utc)
    raise ProviderError("Google Calendar returned an event without a time")


def _rfc3339(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _to_event(item: dict) -> CalendarEventData:
    start, end = _event_time(item.get("start") or {}), _event_time(item.get("end") or {})
    if end <= start:
        raise ProviderError("Google Calendar returned an event ending before it starts")
    rrule = None
    for rule in item.get("recurrence") or []:
        if isinstance(rule, str) and rule.upper().startswith("RRULE:"):
            rrule = rule[6:]
            break
    return CalendarEventData(
        uid=str(item.get("id") or ""), summary=str(item.get("summary") or ""),
        start=start, end=end, status=str(item.get("status") or "tentative").upper(),
        rrule=rrule)


class GoogleCalendar:
    """CalendarProvider over the primary Google Calendar."""
    name = "google"

    def __init__(self, db: Database, cfg: Config, material: str,
                 account: str | None = None) -> None:
        self.db, self.cfg, self.material = db, cfg, material
        self.account = account

    def _headers(self) -> dict:
        token = access_token(self.db, self.cfg, self.material, "google", self.account)
        return {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    # --- read ----------------------------------------------------------
    def list_events(self, start: datetime, end: datetime) -> list[CalendarEventData]:
        if end <= start:
            raise ProviderError("end must be after start")
        query = urllib.parse.urlencode({
            "timeMin": _rfc3339(start), "timeMax": _rfc3339(end),
            "singleEvents": "true", "orderBy": "startTime", "maxResults": 2500,
        })
        url = f"{CAL}/calendars/primary/events?{query}"
        out: list[CalendarEventData] = []
        for _ in range(_MAX_PAGES):
            data = http.request_json("GET", url, headers=self._headers())
            for item in data.get("items") or []:
                if str(item.get("status") or "").lower() == "cancelled":
                    continue
                try:
                    out.append(_to_event(item))
                except ProviderError:
                    continue  # an unreadable event is skipped, never guessed
            token = data.get("nextPageToken")
            if not token:
                break
            url = f"{CAL}/calendars/primary/events?{query}&pageToken={urllib.parse.quote(str(token))}"
        return out

    def free_busy(self, start: datetime, end: datetime) -> list[BusyBlock]:
        if end <= start:
            raise ProviderError("end must be after start")
        data = http.request_json(
            "POST", f"{CAL}/freeBusy", headers=self._headers(),
            json_body={"timeMin": _rfc3339(start), "timeMax": _rfc3339(end),
                       "items": [{"id": "primary"}]})
        calendars = data.get("calendars") or {}
        busy = ((calendars.get("primary") or {}).get("busy") or [])
        return [BusyBlock(_parse(b.get("start")), _parse(b.get("end")))
                for b in busy if b.get("start") and b.get("end")]

    # --- write ---------------------------------------------------------
    def _payload(self, event: CalendarEventData) -> dict:
        payload = {
            "summary": (event.summary or "")[:300],
            "start": {"dateTime": _rfc3339(event.start), "timeZone": "UTC"},
            "end": {"dateTime": _rfc3339(event.end), "timeZone": "UTC"},
            "status": "tentative" if (event.status or "").upper() == "TENTATIVE" else "confirmed",
        }
        if event.rrule:
            payload["recurrence"] = [("RRULE:" + event.rrule)[:1000]]
        return payload

    def create_event(self, event: CalendarEventData) -> CalendarEventData:
        if event.end <= event.start:
            raise ProviderError("event must end after it starts")
        data = http.request_json("POST", f"{CAL}/calendars/primary/events",
                                 headers=self._headers(), json_body=self._payload(event),
                                 expect=(200, 201))
        return _to_event(data)

    def update_event(self, uid: str, **changes) -> CalendarEventData:
        allowed = {"summary", "start", "end", "status", "rrule"}
        unknown = set(changes) - allowed
        if unknown:
            raise ProviderError(f"cannot update {sorted(unknown)}")
        current = http.request_json(
            "GET", f"{CAL}/calendars/primary/events/{urllib.parse.quote(uid, safe='')}",
            headers=self._headers())
        start = (changes.get("start") or _event_time(current.get("start") or {}))
        end = (changes.get("end") or _event_time(current.get("end") or {}))
        if end <= start:
            raise ProviderError("event must end after it starts")
        payload: dict = {}
        if "summary" in changes:
            payload["summary"] = str(changes["summary"] or "")[:300]
        if "start" in changes or "end" in changes:
            payload["start"] = {"dateTime": _rfc3339(start), "timeZone": "UTC"}
            payload["end"] = {"dateTime": _rfc3339(end), "timeZone": "UTC"}
        if "status" in changes:
            payload["status"] = ("tentative" if str(changes["status"]).upper() == "TENTATIVE"
                                 else "confirmed")
        if "rrule" in changes:
            payload["recurrence"] = ([f"RRULE:{changes['rrule']}"] if changes["rrule"] else [])
        if not payload:
            raise ProviderError("nothing to update")
        data = http.request_json(
            "PATCH", f"{CAL}/calendars/primary/events/{urllib.parse.quote(uid, safe='')}",
            headers=self._headers(), json_body=payload)
        return _to_event(data)

    def delete_event(self, uid: str) -> bool:
        try:
            http.request("DELETE",
                         f"{CAL}/calendars/primary/events/{urllib.parse.quote(uid, safe='')}",
                         headers=self._headers(), expect=(200, 204))
            return True
        except ProviderError as exc:
            if "HTTP 404" in str(exc) or "HTTP 410" in str(exc):
                return False
            raise


__all__ = ["GoogleCalendar"]
