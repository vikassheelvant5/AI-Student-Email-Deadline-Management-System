"""
Symmetric token encryption utility for securing OAuth access and refresh tokens at rest.
Uses Fernet (AES-128-CBC + HMAC-SHA256) from cryptography.
"""

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app, has_app_context

ENC_PREFIX = "enc:v1:"


class TokenCipher:
    """Encrypts and decrypts sensitive OAuth credentials stored in SQLite/MySQL."""

    @staticmethod
    def _get_fernet():
        raw_key = ""
        secret = "student-ai-fallback-key"

        if has_app_context():
            raw_key = (current_app.config.get("TOKEN_ENCRYPTION_KEY") or "").strip()
            secret = current_app.config.get("SECRET_KEY") or secret
        else:
            raw_key = os.environ.get("TOKEN_ENCRYPTION_KEY", "").strip()
            secret = os.environ.get("SECRET_KEY", secret)

        if raw_key:
            try:
                # If already a valid 32-byte url-safe base64 Fernet key
                return Fernet(raw_key.encode("utf-8"))
            except Exception:
                # Derive deterministic 32-byte url-safe base64 key from passphrase
                digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
                return Fernet(base64.urlsafe_b64encode(digest))

        # Derive key from Flask SECRET_KEY with application-specific domain separator
        derived = hashlib.sha256(f"student-ai-token-cipher:{secret}".encode()).digest()
        return Fernet(base64.urlsafe_b64encode(derived))

    @classmethod
    def encrypt_token(cls, plaintext: str | None) -> str | None:
        """Encrypts plaintext token if non-empty and not already encrypted."""
        if not plaintext:
            return plaintext
        if isinstance(plaintext, str) and plaintext.startswith(ENC_PREFIX):
            return plaintext
        fernet = cls._get_fernet()
        cipher_bytes = fernet.encrypt(plaintext.encode("utf-8"))
        return f"{ENC_PREFIX}{cipher_bytes.decode('utf-8')}"

    @classmethod
    def decrypt_token(cls, value: str | None) -> str | None:
        """Decrypts encrypted token; transparently passes through legacy plaintext values."""
        if not value:
            return value
        if not isinstance(value, str) or not value.startswith(ENC_PREFIX):
            return value
        token_payload = value[len(ENC_PREFIX) :]
        fernet = cls._get_fernet()
        try:
            return fernet.decrypt(token_payload.encode("utf-8")).decode("utf-8")
        except InvalidToken as err:
            raise ValueError(
                "Unable to decrypt stored OAuth token. Ensure SECRET_KEY / TOKEN_ENCRYPTION_KEY matches."
            ) from err
