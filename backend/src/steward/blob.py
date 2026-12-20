"""Optional Vercel Blob storage for raw email archives.

Storage is best-effort: email processing must never fail because Blob is unavailable.
"""
from __future__ import annotations

import logging

from .config import Config

log = logging.getLogger("steward.blob")


class BlobStorage:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.enabled = bool(cfg.blob_enabled) and cfg.blob_access in ("public", "private")
        self.access = cfg.blob_access if cfg.blob_access in ("public", "private") else "private"

    def put(self, pathname: str, data: bytes, content_type: str = "message/rfc822") -> str | None:
        """Upload bytes and return a delivery URL, or None when disabled/failed."""
        if not self.enabled:
            return None
        try:
            from vercel.blob import sync as blob
            res = blob.put_blob(
                pathname, data, access=self.access, content_type=content_type,
                add_random_suffix=True,
            )
            return getattr(res, "url", None)
        except Exception as e:  # noqa: BLE001 - storage degradation must not stop the agent
            log.warning("blob upload failed for %s: %s", pathname, type(e).__name__)
            return None
