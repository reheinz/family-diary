"""Choose which Immich to use: the default Immich (Admin → Connections) or a diary-specific Immich (Admin → Diaries).

- Own-Immich URL/key are stored in app_settings as 'dimmich_url:<diary id>' · 'dimmich_key:<diary id>'
  (same place and method as the default Immich key; the UI shows only the last 4 characters).
- The connection scope (Docker env IMMICH_ALLOWED: off/public/all) applies to own Immich as well.
- When fetching a photo: if attached to a visible entry, that diary's Immich; otherwise the Immich of the diary the client sent (ctx);
  otherwise the default Immich. Permission is checked first by access.allowed_assets(ctx).
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import access, settings_store
from .immich import ImmichClient
from .models import User


def _k(kind: str, diary_id: int) -> str:
    return f"dimmich_{kind}:{int(diary_id)}"


def diary_conf(diary_id: int) -> dict:
    url, key = settings_store.get(_k("url", diary_id)), settings_store.get(_k("key", diary_id))
    return {"enabled": settings_store.immich_allowed() and bool(url and key), "url": url, "key": key}


def save_keys(db: Session, diary_id: int, url: str | None, key: str | None) -> None:
    """None deletes. The caller commits."""
    settings_store.set_many(db, {_k("url", diary_id): url or None, _k("key", diary_id): key or None})


def client(diary_id: int | None) -> ImmichClient:
    """diary_id None means the default Immich, otherwise that diary's own Immich."""
    if diary_id is None:
        return ImmichClient()
    c = diary_conf(diary_id)
    if not c["enabled"]:
        raise HTTPException(status_code=503, detail="이 일기장의 전용 Immich 가 연결되어 있지 않아요. 관리자에게 연결을 부탁하세요.")
    return ImmichClient(c["url"], c["key"])


def client_for_diary(db: Session, diary_id: int | None) -> ImmichClient:
    """By diary ID: that Immich for own-Immich diaries, otherwise the default Immich."""
    return client(diary_id if access.is_own_immich(db, diary_id) else None)


def conn_of_asset(db: Session, user: User | None, asset_id: str, ctx: int | None = None, linked=None) -> int | None:
    """Connection to fetch this photo from (own-Immich diary ID, None for the default)."""
    if user is None:                       # Background jobs (fingerprint relinking etc.): based on the attached diary
        return access.asset_diaries(db, None, [asset_id]).get(asset_id)
    return access.asset_conns(db, user, [asset_id], ctx, linked).get(asset_id, ctx)


def on_for(db: Session, diary_id: int | None) -> bool:
    """Whether Immich can be used in that diary (whether to show Immich features in the UI)."""
    if access.is_own_immich(db, diary_id):
        return diary_conf(diary_id)["enabled"]
    return settings_store.immich_on()
