"""Stores each diary's Google Drive folder listing in the DB (drive_media) and looks files up by capture date."""
from __future__ import annotations

import asyncio
import os
from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import gdrive
from .models import Diary, DriveMedia, DriveSync

_locks: dict[int, asyncio.Lock] = {}

# Google Drive videos travel as originals with no transcoding (Google → NAS → phone), so only very short ones are attached.
# Also skip ones whose duration is still unknown (Drive still processing). Change with env GDRIVE_MAX_VIDEO_SECONDS (seconds).
MAX_VIDEO_SECONDS = int(os.environ.get("GDRIVE_MAX_VIDEO_SECONDS", "10"))


def video_ok(duration) -> bool:
    return duration is not None and duration <= MAX_VIDEO_SECONDS


async def ensure_synced(db: Session, diary: Diary, force: bool = False) -> DriveSync:
    """Re-fetch if the list is old (SYNC_SECONDS) or the folder changed. If fetching fails, report why."""
    folder = gdrive.parse_folder(diary.drive_folder)
    if not folder:
        raise HTTPException(status_code=400, detail=f"'{diary.name}' 일기장에 구글 드라이브 폴더가 연결되어 있지 않아요. 관리자에게 부탁하세요.")
    lock = _locks.setdefault(diary.id, asyncio.Lock())
    db.commit()          # Do not hold a DB connection while queuing for another request that is fetching the list
    async with lock:
        st = db.get(DriveSync, diary.id)
        fresh = (st is not None and st.folder_id == folder and st.synced_at is not None and not st.error
                 and (datetime.utcnow() - st.synced_at).total_seconds() < gdrive.SYNC_SECONDS)
        if fresh and not force:
            return st
        # Return the connection first so the DB connection/lock is not held while scanning the folder on Google (tens of seconds for big folders)
        db.commit()
        try:
            files = await gdrive.list_folder_media(folder)
        except HTTPException as exc:
            st = db.get(DriveSync, diary.id)
            if st is None:
                st = DriveSync(diary_id=diary.id)
                db.add(st)
            st.folder_id, st.error = folder, str(exc.detail)[:300]
            db.commit()
            # Keep using the previously stored list if there is one (when Google is briefly unavailable)
            if st.count and not force:
                return st
            raise
        # If the admin changed the folder meanwhile, do not store the old folder's list (so photos from the old folder cannot be picked)
        now_folder = gdrive.parse_folder(db.scalar(select(Diary.drive_folder).where(Diary.id == diary.id)) or "")
        if now_folder != folder:
            raise HTTPException(status_code=409, detail="받는 사이에 드라이브 폴더가 바뀌었어요. 다시 시도해 주세요.")
        st = db.get(DriveSync, diary.id)
        if st is None:
            st = DriveSync(diary_id=diary.id)
            db.add(st)
        db.execute(delete(DriveMedia).where(DriveMedia.diary_id == diary.id))
        seen = set()
        for f in files:
            if f["id"] in seen:
                continue
            seen.add(f["id"])
            db.add(DriveMedia(diary_id=diary.id, **gdrive.media_row(f)))
        st.folder_id, st.synced_at, st.count, st.error = folder, datetime.utcnow(), len(seen), ""
        db.commit()
        return st


def find(db: Session, diary_id: int, start: date, end: date, videos: bool | None = None) -> list[DriveMedia]:
    """Photos/videos taken between start and end (inclusive), ordered by capture time. videos: True videos only, False photos only, None both"""
    q = select(DriveMedia).where(DriveMedia.diary_id == diary_id, DriveMedia.taken_day >= start, DriveMedia.taken_day <= end)
    if videos is not None:
        q = q.where(DriveMedia.is_video.is_(videos))
    return list(db.scalars(q.order_by(DriveMedia.taken_at, DriveMedia.name)).all())


def as_asset(m: DriveMedia) -> dict:
    """Shape the photo picker can use like an Immich item"""
    return {
        "id": gdrive.PREFIX + m.file_id,
        "type": "VIDEO" if m.is_video else "IMAGE",
        "localDateTime": m.taken_at.isoformat(),
        "fileCreatedAt": m.taken_at.isoformat(),
        "originalFileName": m.name,
        "checksum": m.sha1 or m.md5,
        "is_video": bool(m.is_video),
        "duration_sec": m.duration,
        "source": "gdrive",
    }


def by_sha1(db: Session, sha1: str) -> list[DriveMedia]:
    """Files in the stored Drive lists with the same fingerprint (the same photo moved to another folder/account)"""
    if not sha1:
        return []
    return list(db.scalars(select(DriveMedia).where(DriveMedia.sha1 == sha1)).all())


def lookup(db: Session, asset_ids: list[str]) -> dict[str, DriveMedia]:
    """'gd_…' ID → one row of the stored lists (from any diary)"""
    fids = [a[len(gdrive.PREFIX):] for a in asset_ids if gdrive.is_asset(a)]
    if not fids:
        return {}
    out = {}
    for m in db.scalars(select(DriveMedia).where(DriveMedia.file_id.in_(fids))).all():
        out.setdefault(gdrive.PREFIX + m.file_id, m)
    return out
