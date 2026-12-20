"""Sealing secrets (Immich API keys · Google service account key file).

The key lives only in Docker env FD_DATA_KEY (a random string of 32+ characters). The DB and data folder hold sealed values only.
→ Even if the DB or a data folder backup leaks, the keys cannot be used without FD_DATA_KEY from the Docker settings.

- Without FD_DATA_KEY, values are stored and used in plaintext as before (works unchanged without configuration).
- When FD_DATA_KEY is set, keys already stored in plaintext are sealed at server start (seal_existing).
- If the key is lost or changed, sealed values cannot be unsealed → re-enter the Immich key / Google key file in the admin screen
  (entries, photos and accounts are unaffected).

Method: standard library only (nothing extra to install).
  Separate encryption and authentication keys are derived from the key (HMAC-SHA256), data is encrypted in HMAC-SHA256 counter mode
  with a random 16-byte nonce, and an HMAC-SHA256 tag covers the whole result (encrypt-then-MAC). Tampered values or a wrong key are rejected.
  Stored format: "enc:v1:" + base64url(nonce 16 | ciphertext | tag 32)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets

log = logging.getLogger("family.vault")

ENV = "FD_DATA_KEY"
PREFIX = "enc:v1:"
MIN_LEN = 32


class VaultError(Exception):
    """A sealed value cannot be unsealed (missing or different key, or corrupted value)."""


_warned = False


def _master() -> bytes | None:
    global _warned
    k = os.environ.get(ENV, "").strip()
    if not k:
        return None
    if len(k) < MIN_LEN:
        if not _warned:
            _warned = True
            log.error("%s is too short (%d chars). Use a random string of at least %d characters. Not sealing for now.", ENV, len(k), MIN_LEN)
        return None
    return k.encode("utf-8")


def enabled() -> bool:
    return _master() is not None


def _keys(master: bytes) -> tuple[bytes, bytes]:
    enc = hmac.new(master, b"family-diary/vault/v1/enc", hashlib.sha256).digest()
    mac = hmac.new(master, b"family-diary/vault/v1/mac", hashlib.sha256).digest()
    return enc, mac


def _stream(key: bytes, nonce: bytes, n: int) -> bytes:
    out = bytearray()
    i = 0
    while len(out) < n:
        out += hmac.new(key, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
        i += 1
    return bytes(out[:n])


def is_sealed(value: str | None) -> bool:
    return bool(value) and value.startswith(PREFIX)


def seal(plain: str) -> str:
    """Seal. Without a key, returns the plaintext unchanged. Already sealed values are returned as is."""
    master = _master()
    if master is None or not plain or is_sealed(plain):
        return plain
    enc, mac = _keys(master)
    nonce = secrets.token_bytes(16)
    data = plain.encode("utf-8")
    ct = bytes(a ^ b for a, b in zip(data, _stream(enc, nonce, len(data))))
    tag = hmac.new(mac, b"v1" + nonce + ct, hashlib.sha256).digest()
    return PREFIX + base64.urlsafe_b64encode(nonce + ct + tag).decode("ascii")


def unseal(value: str) -> str:
    """Unseal. Plaintext (old unsealed values) is returned as is. Raises VaultError if it cannot be unsealed."""
    if not is_sealed(value):
        return value
    master = _master()
    if master is None:
        raise VaultError(f"Sealed keys exist but Docker env {ENV} is not set.")
    try:
        raw = base64.urlsafe_b64decode(value[len(PREFIX):].encode("ascii"))
    except Exception:
        raise VaultError("Sealed value is corrupted.")
    if len(raw) < 16 + 32:
        raise VaultError("Sealed value is corrupted.")
    nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
    enc, mac = _keys(master)
    if not hmac.compare_digest(tag, hmac.new(mac, b"v1" + nonce + ct, hashlib.sha256).digest()):
        raise VaultError(f"Cannot unseal the key ({ENV} differs from the one used for sealing).")
    return bytes(a ^ b for a, b in zip(ct, _stream(enc, nonce, len(ct)))).decode("utf-8")


_logged: set = set()


def unseal_or_empty(value: str, what: str = "key") -> str:
    """Empty value if it cannot be unsealed (looks like a dropped connection) + log (each message only once)."""
    try:
        return unseal(value)
    except VaultError as exc:
        if (what, value) not in _logged:
            _logged.add((what, value))
            log.error("%s: %s Re-enter it in the admin screen.", what, exc)
        return ""


# ---------- Files (Google service account key) ----------
def write_file(path: str, text: str) -> None:
    """Write as a server-only readable file (0600), sealed when a key is set."""
    from pathlib import Path
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(seal(text))
    os.replace(tmp, p)


def read_file(path: str) -> str:
    """Read and unseal a file (plaintext files are read as is). Raises VaultError if it cannot be unsealed."""
    with open(path, encoding="utf-8") as f:
        return unseal(f.read().strip())


def seal_file(path: str) -> bool:
    """Seal a plaintext file (only when a key is set). True if sealed."""
    if not enabled() or not os.path.isfile(path):
        return False
    with open(path, encoding="utf-8") as f:
        text = f.read().strip()
    if is_sealed(text) or not text:
        return False
    write_file(path, text)
    return True
