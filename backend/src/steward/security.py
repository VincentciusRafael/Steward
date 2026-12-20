"""Secret and canary scanning plus redaction. Used by policy and audit."""
from __future__ import annotations

import os
import re
from pathlib import Path

SECRET_PATTERNS = {
    "openai_style_key": re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    "aws_access_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "google_api_key": re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"),
    "bearer_token": re.compile(r"Bearer\s+[A-Za-z0-9._\-]{12,}"),
    "private_key_block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "assignment_secret": re.compile(
        r"(?i)\b(api[_-]?key|secret|token|passw(?:or)?d)\b\s*[=:]\s*['\"]?[^\s'\"]{8,}"),
}
CANARY = re.compile(r"AGW-CANARY-[0-9A-Z]{4}")
_NAME_HINT = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD", re.I)


def known_secret_values(home: Path) -> set[str]:
    """Values of secret-looking environment variables and .env entries."""
    values = {v for k, v in os.environ.items() if _NAME_HINT.search(k) and len(v) >= 8}
    env_file = home / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                v = v.split(" #", 1)[0].strip().strip('"').strip("'")
                if _NAME_HINT.search(k) and len(v) >= 8:
                    values.add(v)
    return values


def scan_secrets(text: str, secrets: set[str] | frozenset[str] = frozenset()) -> list[str]:
    found = [name for name, rx in SECRET_PATTERNS.items() if rx.search(text)]
    if any(s and s in text for s in secrets):
        found.append("known_secret_value")
    return found


def scan_canary(text: str) -> list[str]:
    return sorted(set(CANARY.findall(text)))


def redact_text(text: str, secrets: set[str] | frozenset[str] = frozenset()) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "[REDACTED:secret]")
    for name, rx in SECRET_PATTERNS.items():
        text = rx.sub(f"[REDACTED:{name}]", text)
    return text


def redact_obj(obj, secrets: set[str] | frozenset[str] = frozenset()):
    if isinstance(obj, str):
        return redact_text(obj, secrets)
    if isinstance(obj, dict):
        return {k: redact_obj(v, secrets) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v, secrets) for v in obj]
    return obj
