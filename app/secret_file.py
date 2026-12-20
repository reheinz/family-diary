"""Secret used to sign login cookies.

- Uses SESSION_SECRET from Docker env if set.
- Otherwise generates 64 random characters on first start, stores them in /app/data/.session_secret (server-only readable) and keeps using them.
  It sits in the same folder as the DB, so it is backed up with the DB.
- If lost or deleted, a new one is generated and every device is simply logged out once (entries, accounts and passwords are unaffected).
"""
from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path

SECRET_PATH = Path(os.environ.get("SESSION_SECRET_FILE", "/app/data/.session_secret"))
MIN_LEN = 32


def session_secret() -> str:
    env = os.environ.get("SESSION_SECRET", "").strip()
    if env:
        return env
    try:
        cur = SECRET_PATH.read_text(encoding="utf-8").strip()
        if len(cur) >= MIN_LEN:
            return cur
    except FileNotFoundError:
        pass
    new = secrets.token_urlsafe(48)                    # 64 chars
    SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SECRET_PATH.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(new)
    os.replace(tmp, SECRET_PATH)
    logging.getLogger("family.app").warning("Created a new login secret (%s). Every device must log in again once.", SECRET_PATH)
    return new
