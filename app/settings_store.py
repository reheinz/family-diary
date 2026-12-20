"""Server connection settings set in the admin screen (Immich URL, API key, ...).

- Values live in the DB table app_settings. API keys are never sent back to the UI (last 4 characters only).
- Docker env IMMICH_ALLOWED only sets the allowed Immich scope (off if missing).
- API keys (immich_api_key, dimmich_key:<diary>) are sealed when Docker env FD_DATA_KEY is set (vault.py).
  The DB holds only sealed values; the server unseals them on read. Without FD_DATA_KEY, plaintext as before.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import vault
from .database import engine
from .models import AppSetting

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "vals": {}}
CACHE_SECONDS = 5


def is_secret(key: str) -> bool:
    """Values stored sealed (API keys)"""
    return key == "immich_api_key" or key.startswith("dimmich_key:")


def _load() -> dict:
    with _lock:
        if time.time() - _cache["at"] < CACHE_SECONDS:
            return _cache["vals"]
        try:
            with Session(engine) as db:
                vals = {r.key: r.value for r in db.scalars(select(AppSetting)).all()}
        except Exception:            # E.g. when the table does not exist yet (first start)
            vals = {}
        for k, v in vals.items():    # Sealed keys are unsealed in memory only (if unsealing fails, empty value → looks like the connection is off)
            if is_secret(k) and vault.is_sealed(v):
                vals[k] = vault.unseal_or_empty(v, f"setting {k}")
        _cache["vals"], _cache["at"] = vals, time.time()
        return vals


def invalidate() -> None:
    with _lock:
        _cache["at"] = 0.0


def get(key: str, default: str = "") -> str:
    return _load().get(key, default)


def set_many(db: Session, values: dict[str, str | None]) -> None:
    """Store values (None deletes). The caller commits."""
    for k, v in values.items():
        if v is not None and is_secret(k):
            v = vault.seal(v)
        row = db.get(AppSetting, k)
        if v is None:
            if row is not None:
                db.delete(row)
        elif row is None:
            db.add(AppSetting(key=k, value=v))
        else:
            row.value = v
    invalidate()


def seal_existing(db: Session) -> int:
    """First start with FD_DATA_KEY: seal API keys stored in plaintext. Returns the number sealed."""
    if not vault.enabled():
        if any(is_secret(r.key) and vault.is_sealed(r.value) for r in db.scalars(select(AppSetting)).all()):
            logging.getLogger("family.vault").error("Sealed API keys exist but Docker env %s is not set. Immich will appear disconnected.", vault.ENV)
        return 0
    n = 0
    for r in db.scalars(select(AppSetting)).all():
        if is_secret(r.key) and r.value and not vault.is_sealed(r.value):
            r.value = vault.seal(r.value)
            n += 1
    if n:
        db.commit()
        invalidate()
    return n


URL_RE = re.compile(r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?(/[A-Za-z0-9._~\-/]*)?$")


def clean_url(url: str) -> str:
    """Accept only http(s)://host[:port][/path]. Trailing / and /api are removed (the app appends /api)."""
    u = (url or "").strip().rstrip("/")
    if "://" in u:                                   # Accept uppercase like Https:// too (phone auto-capitalization)
        scheme, rest = u.split("://", 1)
        u = scheme.lower() + "://" + rest
    if u.endswith("/api"):
        u = u[:-4]
    return u if URL_RE.match(u) else ""


def immich_mode() -> str:
    """Allowed Immich scope set by Docker env IMMICH_ALLOWED. Safe by default: off unless set.
    - missing/false → 'off'   : Immich is not used at all (default)
    - public        → 'public': only https addresses reachable from the internet (when giving admin accounts to other families)
    - true          → 'all'   : any address (for your own server: home Immich over http)
    'public' and 'off' prevent an admin from entering another home device's address in the Immich field
    and making the server connect to it (internal network probing)."""
    v = os.environ.get("IMMICH_ALLOWED", "").strip().lower()
    if v in ("public", "https"):
        return "public"
    if v in ("1", "true", "yes", "on", "all"):
        return "all"
    return "off"


def immich_allowed() -> bool:
    return immich_mode() != "off"


def immich_conf() -> dict:
    """Immich connection to use now: {enabled, url, key, source('db'|'blocked'|'')}"""
    if not immich_allowed():
        return {"enabled": False, "url": "", "key": "", "source": "blocked"}
    url, key = get("immich_url"), get("immich_api_key")
    on = get("immich_enabled") == "1"
    return {"enabled": bool(on and url and key), "url": url, "key": key, "source": "db" if (url or key) else ""}


def immich_on() -> bool:
    return immich_conf()["enabled"]


# ---------- Photo info visibility (for people outside the core family) ----------
# The core family (owners of the Immich library) always sees everything. For others (grandparents, relatives, ...):
# Location: exact / coarse (2 decimals, about 1 km) / hide   default coarse
# People: show (names/ages of people in photos) / hide       default hide
PRIVACY_LOCATION = ("exact", "coarse", "hide")
PRIVACY_PEOPLE = ("show", "hide")


def privacy() -> dict:
    loc = get("privacy_location") or "coarse"
    ppl = get("privacy_people") or "hide"
    return {"location": loc if loc in PRIVACY_LOCATION else "coarse",
            "people": ppl if ppl in PRIVACY_PEOPLE else "hide"}
