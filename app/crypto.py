"""App-level AES-GCM for sensitive columns, plus a keyed hash for exact-match search.

The key comes from DATA_ENCRYPTION_KEY (32 random bytes, urlsafe base64) and never
reaches the database. Host disk encryption (LUKS/BitLocker) is the other half.
"""

import base64
import hashlib
import hmac
import os

import sqlalchemy as sa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flask import current_app

NONCE_BYTES = 12


def load_key(encoded: str | None) -> bytes:
    try:
        key = base64.urlsafe_b64decode(encoded or "")
    except ValueError:
        key = b""
    if len(key) != 32:
        raise RuntimeError("DATA_ENCRYPTION_KEY must be 32 bytes, urlsafe-base64 encoded")
    return key


def _key() -> bytes:
    return load_key(current_app.config["DATA_ENCRYPTION_KEY"])


# shortcut: no key versioning or per-row AAD, so rotating the key means re-encrypting
# every row; add a version byte and bind the row id as AAD before real data goes in.
def encrypt(plaintext: str) -> str:
    nonce = os.urandom(NONCE_BYTES)
    sealed = AESGCM(_key()).encrypt(nonce, plaintext.encode(), None)
    return base64.b64encode(nonce + sealed).decode()


def decrypt(token: str) -> str:
    raw = base64.b64decode(token)
    return AESGCM(_key()).decrypt(raw[:NONCE_BYTES], raw[NONCE_BYTES:], None).decode()


def blind_index(value: str) -> str:
    """Same input (ignoring case, spaces and dashes) gives the same hash; the hash reveals nothing without the key."""
    normalised = "".join(value.split()).replace("-", "").upper()
    index_key = hmac.digest(_key(), b"blind-index-v1", hashlib.sha256)
    return hmac.new(index_key, normalised.encode(), hashlib.sha256).hexdigest()


class EncryptedString(sa.TypeDecorator):
    impl = sa.Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else encrypt(value)

    def process_result_value(self, value, dialect):
        return None if value is None else decrypt(value)


class EncryptedBytes(sa.TypeDecorator):
    """Uploaded files: AES-GCM over the raw bytes, stored as nonce + ciphertext."""

    impl = sa.LargeBinary
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        nonce = os.urandom(NONCE_BYTES)
        return nonce + AESGCM(_key()).encrypt(nonce, value, None)

    def process_result_value(self, value, dialect):
        return None if value is None else AESGCM(_key()).decrypt(value[:NONCE_BYTES], value[NONCE_BYTES:], None)
