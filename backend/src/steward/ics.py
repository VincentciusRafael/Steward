"""Minimal iCalendar reading and writing (standard library only)."""
from __future__ import annotations

import calendar
import os
import re
import tempfile
from datetime import date, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def zone(name: str) -> tzinfo:
    """Resolve an IANA zone name. UTC always works; other zones need the system tz
    database (on Windows: `pip install tzdata`)."""
    if not isinstance(name, str):
        raise ValueError(f"unknown time zone {name!r}")
    if name.upper() == "UTC":
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, KeyError, OSError):
        raise ValueError(
            f"unknown time zone {name!r} (if the name is right, the tz database is missing: "
            "run `pip install tzdata`)") from None


def unfold(text: str) -> str:
    return re.sub(r"\r?\n[ \t]", "", text)


def parse_vevents(text: str) -> list[dict]:
    events: list[dict] = []
    cur: dict | None = None
    depth = 0                       # inside a nested component such as VALARM
    for line in unfold(text).splitlines():
        u = line.strip().upper()
        if u == "BEGIN:VEVENT":
            if cur is not None:     # the previous VEVENT was never closed
                cur["_INCOMPLETE"] = True
                events.append(cur)
            cur, depth = {}, 0
        elif u == "END:VEVENT":
            if cur is not None:
                events.append(cur)
            cur, depth = None, 0
        elif cur is not None and u.startswith("BEGIN:"):
            depth += 1
        elif cur is not None and u.startswith("END:"):
            depth = max(0, depth - 1)
        elif cur is not None and depth == 0 and ":" in line:
            head, value = line.split(":", 1)
            parts = head.split(";")
            name = parts[0].upper()
            params = {p.split("=", 1)[0].upper(): p.split("=", 1)[1]
                      for p in parts[1:] if "=" in p}
            cur[name] = value.strip()
            cur[name + "_PARAMS"] = params
            if name in ("EXDATE", "RDATE"):      # these may appear several times
                cur.setdefault("_MULTI", {}).setdefault(name, []).append((value.strip(), params))
    if cur is not None:             # file ended inside a VEVENT
        cur["_INCOMPLETE"] = True
        events.append(cur)
    return events


def parse_ics_dt(value: str, tzid: str | None = None) -> datetime:
    """Parse an iCalendar date-time. Raises ValueError for anything not real."""
    v = value.strip()
    if v.endswith("Z"):
        return datetime.strptime(v[:-1], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
    if "T" in v:
        if not tzid:
            raise ValueError("floating time without a TZID")
        return datetime.strptime(v, "%Y%m%dT%H%M%S").replace(tzinfo=zone(tzid))
    d = datetime.strptime(v, "%Y%m%d")
    return d.replace(tzinfo=zone(tzid) if tzid else timezone.utc)


def _fmt(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _esc(text: str) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    return text.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;")[:200]


def atomic_write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


EMPTY_CAL = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Steward//Sandbox//EN\r\nEND:VCALENDAR\r\n"


_DUR = re.compile(r"^([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")
_WD = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
_MAX_ITER = 50000


def parse_duration(value: str) -> timedelta:
    m = _DUR.match(value.strip().upper())
    if not m or not any(m.groups()[1:]):
        raise ValueError(f"bad DURATION {value!r}")
    w, d, h, mi, sec = (int(x or 0) for x in m.groups()[1:])
    td = timedelta(weeks=w, days=d, hours=h, minutes=mi, seconds=sec)
    if m.group(1) == "-" or td <= timedelta(0):
        raise ValueError("DURATION must be positive")
    return td


def event_bounds(ev: dict) -> tuple[datetime, datetime]:
    """Start and end of one VEVENT from DTEND, DURATION or the all-day default.
    Raises ValueError/KeyError when the event cannot be placed on the timeline."""
    start = parse_ics_dt(ev["DTSTART"], ev.get("DTSTART_PARAMS", {}).get("TZID"))
    if "DTEND" in ev and "DURATION" in ev:
        raise ValueError("event has both DTEND and DURATION")
    if "DTEND" in ev:
        end = parse_ics_dt(ev["DTEND"], ev.get("DTEND_PARAMS", {}).get("TZID"))
    elif "DURATION" in ev:
        end = start + parse_duration(ev["DURATION"])
    elif "T" not in ev["DTSTART"]:
        end = start + timedelta(days=1)          # RFC 5545: an all-day event lasts one day
    else:
        raise ValueError("timed event has no DTEND or DURATION")
    if end <= start:
        raise ValueError("event ends before it starts")
    return start, end


def _multi_dates(ev: dict, name: str) -> list[datetime]:
    out: list[datetime] = []
    for value, params in ev.get("_MULTI", {}).get(name, []):
        for part in value.split(","):
            part = part.strip()
            if not part:
                continue
            if "/" in part:
                raise ValueError(f"{name} periods are not supported")
            out.append(parse_ics_dt(part, params.get("TZID")))
    return out


def _parse_rrule(value: str) -> dict:
    parts: dict[str, str] = {}
    for p in value.split(";"):
        if not p:
            continue
        if "=" not in p:
            raise ValueError("malformed RRULE")
        k, v = p.split("=", 1)
        parts[k.strip().upper()] = v.strip().upper()
    extra = set(parts) - {"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "BYMONTHDAY", "BYMONTH", "WKST"}
    if extra:
        raise ValueError(f"unsupported RRULE parts {sorted(extra)}")
    freq = parts.get("FREQ")
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        raise ValueError(f"unsupported RRULE frequency {freq!r}")
    if parts.get("WKST", "MO") != "MO":
        raise ValueError("unsupported RRULE WKST")
    interval = int(parts.get("INTERVAL", "1"))
    count = int(parts["COUNT"]) if "COUNT" in parts else None
    if interval < 1 or (count is not None and count < 1):
        raise ValueError("bad RRULE INTERVAL/COUNT")
    if count is not None and "UNTIL" in parts:
        raise ValueError("RRULE has both COUNT and UNTIL")
    byday: list[tuple[int | None, int]] = []
    for tok in filter(None, parts.get("BYDAY", "").split(",")):
        m = re.fullmatch(r"([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)", tok)
        if not m:
            raise ValueError("bad RRULE BYDAY")
        byday.append((int(m.group(1)) if m.group(1) else None, _WD.index(m.group(2))))
    bymonthday = [int(x) for x in filter(None, parts.get("BYMONTHDAY", "").split(","))]
    bymonth = [int(x) for x in filter(None, parts.get("BYMONTH", "").split(","))]
    if any(x == 0 or abs(x) > 31 for x in bymonthday) or any(not 1 <= x <= 12 for x in bymonth):
        raise ValueError("bad RRULE BYMONTHDAY/BYMONTH")
    if any(o is not None for o, _ in byday) and freq != "MONTHLY":
        raise ValueError("ordinal BYDAY is only supported for MONTHLY")
    if freq == "WEEKLY" and bymonthday:
        raise ValueError("unsupported RRULE: WEEKLY with BYMONTHDAY")
    if freq == "MONTHLY" and byday and bymonthday:
        raise ValueError("unsupported RRULE: BYDAY with BYMONTHDAY")
    if freq == "YEARLY" and byday:
        raise ValueError("unsupported RRULE: YEARLY with BYDAY")
    return {"freq": freq, "interval": interval, "count": count, "until": parts.get("UNTIL"),
            "byday": byday, "bymonthday": bymonthday, "bymonth": bymonth}


def _month_days(y: int, m: int, rule: dict, d0: date) -> list[date]:
    dim = calendar.monthrange(y, m)[1]
    if rule["bymonthday"]:
        days = {x if x > 0 else dim + 1 + x for x in rule["bymonthday"]}
        return [date(y, m, d) for d in sorted(days) if 1 <= d <= dim]
    if rule["byday"]:
        found: set[date] = set()
        for ordn, wd in rule["byday"]:
            same = [date(y, m, d) for d in range(1, dim + 1) if date(y, m, d).weekday() == wd]
            if ordn is None:
                found.update(same)
            elif 1 <= abs(ordn) <= len(same):
                found.add(same[ordn - 1] if ordn > 0 else same[ordn])
        return sorted(found)
    return [date(y, m, d0.day)] if d0.day <= dim else []


def _dates(rule: dict, d0: date):
    freq, n, k = rule["freq"], rule["interval"], 0
    wds = sorted({wd for _, wd in rule["byday"]}) or [d0.weekday()]
    guard = 0
    while True:
        # Some rules never produce a date (e.g. MONTHLY;BYMONTH=2;BYMONTHDAY=31),
        # so count every pass, not only the yielded dates, or this loops forever.
        guard += 1
        if guard > _MAX_ITER:
            raise ValueError("RRULE expands too far to check")
        if freq == "DAILY":
            d = d0 + timedelta(days=k * n)
            dim = calendar.monthrange(d.year, d.month)[1]
            ok = (not rule["byday"] or d.weekday() in wds) and \
                 (not rule["bymonthday"] or d.day in rule["bymonthday"]
                  or d.day - dim - 1 in rule["bymonthday"])
            if ok and (not rule["bymonth"] or d.month in rule["bymonth"]):
                yield d
        elif freq == "WEEKLY":
            monday = d0 - timedelta(days=d0.weekday()) + timedelta(weeks=k * n)
            for wd in wds:
                d = monday + timedelta(days=wd)
                if not rule["bymonth"] or d.month in rule["bymonth"]:
                    yield d
        elif freq == "MONTHLY":
            y, m0 = divmod(d0.year * 12 + d0.month - 1 + k * n, 12)
            if not rule["bymonth"] or m0 + 1 in rule["bymonth"]:
                yield from _month_days(y, m0 + 1, rule, d0)
        else:  # YEARLY
            y = d0.year + k * n
            for m in sorted(rule["bymonth"] or [d0.month]):
                for dd in sorted(rule["bymonthday"] or [d0.day]):
                    dim = calendar.monthrange(y, m)[1]
                    dd = dd if dd > 0 else dim + 1 + dd
                    if 1 <= dd <= dim:
                        yield date(y, m, dd)
        k += 1


def occurrences(ev: dict, lo: datetime, hi: datetime) -> list[tuple[datetime, datetime]]:
    """Every occurrence of one event that overlaps [lo, hi). Expands RRULE, RDATE, EXDATE.
    Raises ValueError for recurrence rules this reader does not fully understand."""
    start, end = ev["start"], ev["end"]
    dur = end - start
    starts: list[datetime] = []
    if not ev.get("rrule"):
        starts.append(start)
    else:
        rule = _parse_rrule(ev["rrule"])
        until = None
        if rule["until"]:
            v = rule["until"]
            if v.endswith("Z") or "T" in v:
                until = parse_ics_dt(v, getattr(start.tzinfo, "key", "UTC"))
            else:
                until = datetime.strptime(v, "%Y%m%d").replace(tzinfo=start.tzinfo) + timedelta(days=1)
        excluded = set(ev.get("exdates", []))
        n = iters = 0
        for d in _dates(rule, start.date()):
            iters += 1
            if iters > _MAX_ITER:
                raise ValueError("RRULE expands too far to check")
            if d < start.date():
                continue
            s = datetime(d.year, d.month, d.day, start.hour, start.minute, start.second,
                         tzinfo=start.tzinfo)
            if s < start:
                continue
            if until is not None and (s >= until if "T" not in rule["until"] else s > until):
                break
            if s >= hi:
                break
            n += 1
            if s not in excluded:
                starts.append(s)
            if rule["count"] is not None and n >= rule["count"]:
                break
    starts.extend(ev.get("rdates", []))
    return [(s, s + dur) for s in starts if s < hi and s + dur > lo]


def read_calendar_full(path: Path) -> tuple[list[dict], list[dict]]:
    """Return (readable events, unreadable events). An event Steward cannot place on the
    timeline is reported, never silently dropped."""
    if not path.is_file():
        return [], []
    events: list[dict] = []
    bad: list[dict] = []
    for ev in parse_vevents(path.read_text(encoding="utf-8")):
        try:
            if ev.get("_INCOMPLETE"):
                raise ValueError("VEVENT is not closed")
            start, end = event_bounds(ev)
            if "RRULE" in ev:
                _parse_rrule(ev["RRULE"])
            exdates, rdates = _multi_dates(ev, "EXDATE"), _multi_dates(ev, "RDATE")
        except (KeyError, ValueError) as e:
            bad.append({"uid": ev.get("UID", ""), "summary": ev.get("SUMMARY", ""),
                        "reason": str(e)[:120]})
            continue
        events.append({"uid": ev.get("UID", ""), "summary": ev.get("SUMMARY", ""),
                       "status": ev.get("STATUS", ""), "start": start, "end": end,
                       "rrule": ev.get("RRULE"), "exdates": exdates, "rdates": rdates})
    return events, bad


def read_calendar(path: Path) -> list[dict]:
    """Readable events only (first occurrence of recurring ones). For availability checks use
    `read_calendar_full` and `occurrences` so recurring and unreadable events are not missed."""
    return read_calendar_full(path)[0]


def append_event(path: Path, uid: str, start: datetime, end: datetime,
                 summary: str, status: str = "TENTATIVE") -> None:
    text = path.read_text(encoding="utf-8") if path.is_file() else EMPTY_CAL
    block = ("BEGIN:VEVENT\r\n"
             f"UID:{uid}\r\nDTSTAMP:{_fmt(datetime.now(timezone.utc))}\r\n"
             f"DTSTART:{_fmt(start)}\r\nDTEND:{_fmt(end)}\r\n"
             f"SUMMARY:{_esc(summary)}\r\nSTATUS:{status}\r\nEND:VEVENT\r\n")
    idx = text.rfind("END:VCALENDAR")
    if idx == -1:
        # Never discard events just because the closing line is missing: keep the
        # existing calendar, append the event and close it properly.
        if "BEGIN:VCALENDAR" not in text.upper():
            text, idx = EMPTY_CAL, EMPTY_CAL.rfind("END:VCALENDAR")
        else:
            text = text.rstrip("\r\n") + "\r\n" + block + "END:VCALENDAR\r\n"
            atomic_write(path, text)
            return
    atomic_write(path, text[:idx] + block + text[idx:])
