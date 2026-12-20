"""Authenticated encryption for OAuth tokens at rest (AES-256-GCM).

Tokens are never stored or logged in plaintext. The key is derived from
``STEWARD_TOKEN_ENCRYPTION_KEY`` when set, otherwise from the resolved session
secret, so rotating either invalidates stored tokens (reconnect is required).
"""
from __future__ import annotations

import base64
import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .ports import ProviderError

_VERSION = "v1"
_AAD = b"steward-oauth-token"
_NONCE_BYTES = 12


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value.encode("ascii"))


def _key(material: str) -> bytes:
    if not material or len(material) < 16:
        raise ProviderError(
            "OAuth token storage needs a key: set STEWARD_TOKEN_ENCRYPTION_KEY "
            "(or SESSION_SECRET) with at least 16 characters")
    return hashlib.sha256(b"steward-oauth-key:" + material.encode("utf-8")).digest()


def encrypt_token(plaintext: str, key_material: str) -> str:
    """Encrypt a token for storage. Empty input stays empty (no token stored)."""
    if not plaintext:
        return ""
    nonce = os.urandom(_NONCE_BYTES)
    ciphertext = AESGCM(_key(key_material)).encrypt(nonce, plaintext.encode("utf-8"), _AAD)
    return f"{_VERSION}:{_b64(nonce)}:{_b64(ciphertext)}"


def decrypt_token(stored: str, key_material: str) -> str:
    """Decrypt a stored token. Raises ProviderError (never the raw value)."""
    if not stored:
        return ""
    try:
        version, nonce_b64, ciphertext_b64 = stored.split(":", 2)
    except ValueError:
        raise ProviderError("stored OAuth token is malformed") from None
    if version != _VERSION:
        raise ProviderError("stored OAuth token uses an unsupported format")
    try:
        nonce = _unb64(nonce_b64)
        ciphertext = _unb64(ciphertext_b64)
        return AESGCM(_key(key_material)).decrypt(nonce, ciphertext, _AAD).decode("utf-8")
    except ProviderError:
        raise
    except Exception:  # noqa: BLE001 - never surface crypto internals or plaintext
        raise ProviderError(
            "stored OAuth token could not be decrypted; the encryption key changed. "
            "Reconnect the integration.") from None


__all__ = ["encrypt_token", "decrypt_token"]
