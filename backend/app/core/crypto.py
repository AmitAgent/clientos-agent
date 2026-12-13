"""Field encryption with key rotation (15C).

Message bodies (``communication_logs.body``, unmatched email and WhatsApp bodies) are stored
encrypted with Fernet (AES-128-CBC + HMAC-SHA256). ``FIELD_ENCRYPTION_KEYS`` is a comma-separated
list of Fernet keys: the first encrypts, every key decrypts. To rotate, put a new key first, keep
the old ones, run ``make rotate-field-keys`` (re-encrypts every row with the new key), then drop
the old keys.

Stored values start with ``enc:v1:``. A value without the prefix is plaintext written before
encryption was enabled; it is read as is and encrypted by the rotation command.

Outside production, with no keys set, a fixed development key is used so local data stays
readable between restarts. Production refuses to start without keys (``Settings``).

Encrypted columns cannot be searched or filtered in SQL; only columns that are read whole are
encrypted. Generate a key with ``make field-key``.
"""

from __future__ import annotations

import base64
import hashlib
from functools import lru_cache
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

PREFIX = "enc:v1:"
_DEV_KEY = base64.urlsafe_b64encode(hashlib.sha256(b"clientos-dev-field-key").digest()).decode()


class DecryptionError(Exception):
    pass


def new_key() -> str:
    return Fernet.generate_key().decode()


def parse_keys(raw: str) -> list[str]:
    return [k.strip() for k in raw.split(",") if k.strip()]


@lru_cache(maxsize=8)
def _fernet(keys: tuple[str, ...]) -> MultiFernet:
    return MultiFernet([Fernet(k.encode()) for k in keys])


def _keys() -> tuple[str, ...]:
    from app.core.config import get_settings

    keys = parse_keys(get_settings().field_encryption_keys.get_secret_value())
    return tuple(keys) or (_DEV_KEY,)


def is_encrypted(value: str | None) -> bool:
    return value is not None and value.startswith(PREFIX)


def encrypt(value: str, keys: tuple[str, ...] | None = None) -> str:
    token = _fernet(keys or _keys()).encrypt(value.encode())
    return PREFIX + token.decode()


def decrypt(value: str, keys: tuple[str, ...] | None = None) -> str:
    if not is_encrypted(value):
        return value  # written before encryption was turned on
    try:
        return _fernet(keys or _keys()).decrypt(value[len(PREFIX) :].encode()).decode()
    except InvalidToken as exc:
        raise DecryptionError(
            "Cannot decrypt a field: is its key missing from FIELD_ENCRYPTION_KEYS?"
        ) from exc


def rotate(value: str, keys: tuple[str, ...] | None = None) -> str:
    """Re-encrypt with the current (first) key; plaintext gets encrypted."""
    if not is_encrypted(value):
        return encrypt(value, keys)
    token = _fernet(keys or _keys()).rotate(value[len(PREFIX) :].encode())
    return PREFIX + token.decode()


class EncryptedText(TypeDecorator[str]):
    """A Text column stored encrypted; Python code sees plaintext."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> str | None:
        if value is None:
            return None
        return encrypt(str(value))

    def process_result_value(self, value: Any, dialect: Any) -> str | None:
        if value is None:
            return None
        return decrypt(value)
