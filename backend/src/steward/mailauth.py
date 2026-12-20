"""Parse the receiving MTA's Authentication-Results header (SPF/DKIM/DMARC).

This is advisory evidence only. The policy engine and human review remain the control;
these results just let the sender check hold a message whose domain authentication
clearly failed, and flag mail with no authentication information at all.
"""
from __future__ import annotations

import re

_MECHANISM = re.compile(r"\b(spf|dkim|dmarc)\s*=\s*([A-Za-z]+)", re.I)
_SEVERITY = ["pass", "none", "neutral", "softfail", "policy", "fail", "temperror", "permerror"]


def _rank(result: str) -> int:
    try:
        return _SEVERITY.index(result)
    except ValueError:
        return len(_SEVERITY)


def parse_authentication_results(value: str | None) -> dict:
    """Return {"authserv_id", "spf", "dkim", "dmarc"} from one header value.

    The topmost header is the one added by our own receiving MTA. For repeated
    mechanisms (several DKIM signatures) a pass wins, otherwise the worst result is kept.
    """
    out: dict = {"authserv_id": "", "spf": None, "dkim": None, "dmarc": None}
    text = str(value or "").strip()
    if not text:
        return out
    parts = [p.strip() for p in text.split(";")]
    if parts and parts[0] and "=" not in parts[0]:
        out["authserv_id"] = parts[0].lower()[:120]
    for token in parts:
        m = _MECHANISM.search(token)
        if not m:
            continue
        key, result = m.group(1).lower(), m.group(2).lower()
        current = out.get(key)
        if current is None or result == "pass" or _rank(result) > _rank(current):
            if current == "pass":
                continue
            out[key] = result
    return out


def auth_summary(auth: dict | None) -> str:
    a = auth or {}
    return "SPF={} DKIM={} DMARC={}".format(
        a.get("spf") or "none", a.get("dkim") or "none", a.get("dmarc") or "none")


__all__ = ["parse_authentication_results", "auth_summary"]
