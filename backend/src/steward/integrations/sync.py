"""Pull mail from the configured provider into the normal ingest pipeline.

Fetched messages go through the same sanitization, sender verification, policy
and review path as mail posted to the ingest API. Nothing is processed directly
from the provider.
"""
from __future__ import annotations

from ..agent_service import ingest_raw, safe_filename
from .ports import ProviderError


def pull_mail(runtime, limit: int = 20) -> dict:
    bundle = runtime.integrations()
    messages = bundle.mail_source.fetch(limit)
    ingested: list[str] = []
    duplicates: list[str] = []
    failed: list[dict] = []
    for message in messages:
        name = safe_filename(f"{message.source}-{message.uid}.eml")
        try:
            result = ingest_raw(runtime, message.raw, filename=name, enqueue=True)
        except ValueError as exc:
            # One unreadable message must not stop the rest of the mailbox.
            failed.append({"uid": message.uid[:120], "error": str(exc)[:200]})
            continue
        if result.get("duplicate"):
            duplicates.append(str(result.get("id") or ""))
        else:
            ingested.append(str(result.get("id") or ""))
    return {
        "provider": bundle.mail_provider,
        "fetched": len(messages),
        "ingested": len(ingested),
        "duplicates": len(duplicates),
        "failed": len(failed),
        "errors": failed,
        "inbound_ids": ingested,
    }


__all__ = ["pull_mail"]
