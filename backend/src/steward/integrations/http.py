"""Minimal HTTP client for provider APIs, built on urllib (no extra dependency).

Errors never include the request headers or query string, so access tokens
cannot leak into logs or API responses.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping

from .ports import ProviderError

TIMEOUT_SEC = 30.0
# Tests replace this with a fake opener.
urlopen = urllib.request.urlopen


def _target(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}" if parsed.netloc else parsed.path


def _clean(text: Any, limit: int = 300) -> str:
    return " ".join(str(text).split())[:limit]


def request(method: str, url: str, *, headers: Mapping[str, str] | None = None,
            json_body: Any = None, data: Any = None, timeout: float = TIMEOUT_SEC,
            expect: tuple[int, ...] = (200, 201, 202, 204)) -> tuple[int, bytes, dict]:
    """Perform one HTTP request and return (status, body, response headers)."""
    hdrs = {"User-Agent": "Steward/1.0", **(dict(headers or {}))}
    body: bytes | None = None
    if json_body is not None:
        body = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif data is not None:
        if isinstance(data, Mapping):
            body = urllib.parse.urlencode(dict(data)).encode("utf-8")
        elif isinstance(data, str):
            body = data.encode("utf-8")
        else:
            body = bytes(data)
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method.upper())
    try:
        resp = urlopen(req, timeout=timeout)
        try:
            status = int(getattr(resp, "status", 200) or 200)
            payload = b"" if method.upper() == "HEAD" else resp.read()
            resp_headers = dict(getattr(resp, "headers", {}) or {})
        finally:
            close = getattr(resp, "close", None)
            if callable(close):
                close()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - the error body is best effort
            detail = ""
        raise ProviderError(
            f"{method.upper()} {_target(url)} failed with HTTP {exc.code}: "
            f"{_clean(detail) or _clean(exc.reason)}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise ProviderError(f"{method.upper()} {_target(url)} failed: {_clean(reason)}") from None
    if expect and status not in expect:
        raise ProviderError(f"{method.upper()} {_target(url)} returned HTTP {status}")
    return status, payload, resp_headers


def request_json(method: str, url: str, **kwargs) -> dict:
    _, payload, _ = request(method, url, **kwargs)
    if not payload:
        return {}
    try:
        parsed = json.loads(payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ProviderError(f"{method.upper()} {_target(url)} returned invalid JSON") from None
    if not isinstance(parsed, dict):
        raise ProviderError(f"{method.upper()} {_target(url)} returned unexpected JSON")
    return parsed


__all__ = ["request", "request_json", "urlopen", "TIMEOUT_SEC"]
