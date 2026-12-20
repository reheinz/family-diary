from datetime import date, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models import DiaryEntry, EntryPhoto, Diary
from app.models import User
from app import access
from app.immich import ImmichClient, MAX_VIDEO_SECONDS
from app import immich_scope
from app import gcal
from app import drive_index

MAX_AUTO_VIDEOS = 2          # At most 2 short videos per day in the auto diary

def _pick_spread(assets, n=4):
    assets = sorted(assets, key=lambda a: a.get("localDateTime") or a.get("fileCreatedAt") or "")
    if len(assets) <= n:
        return assets
    step = (len(assets) - 1) / (n - 1)
    return [assets[round(i * step)] for i in range(n)]

async def _photos_for_day(client, d, pid):
    items = []
    if pid:
        res = await client.search(d, None, None, pid, 1, 100)
        items = res.get("items", [])
    if not items:
        res = await client.search(d, None, None, None, 1, 100)
        items = res.get("items", [])
    return items

async def _videos_for_day(client, d, pid):
    items = []
    if pid:
        res = await client.search(d, None, None, pid, 1, 30, media="video")
        items = res.get("items", [])
    if not items:
        res = await client.search(d, None, None, None, 1, 30, media="video")
        items = res.get("items", [])
    return sorted(items, key=lambda a: a.get("localDateTime") or a.get("fileCreatedAt") or "")

def _labels_for_day(events, day_iso, order):
    """events: events already filtered by the diary's labels (gcal.classify_events). order: the diary's labels (in order)."""
    cands = [ev for ev in events if ev["start"] <= day_iso <= ev["end"]]
    if not cands:
        return "", None
    cats = {ev["category"] for ev in cands if ev.get("category")}     # Events without a label (the 'all events' mode) get a title only
    label = ",".join(k for k in order if k in cats)
    cands.sort(key=lambda ev: (ev["priority"], ev["start"]))
    return label, (cands[0].get("title") or "").strip() or None      # Title with the label prefix removed

async def run_month(db: Session, start: date, end: date, do_photos: bool, do_titles: bool, overwrite: bool, user: User,
                    videos: bool = False, target_diary_id: int | None = None):
    report = {"photos": 0, "titles": 0, "created": 0, "days": 0}

    # Diary to fill: the diary being viewed (if I can write to it), otherwise the first diary I can write to
    writable = access.writable_diary_ids(db, user)
    diary_id = target_diary_id if target_diary_id in writable else (writable[0] if writable else None)
    if diary_id is None:
        raise RuntimeError("쓸 수 있는 일기장이 없습니다.")
    diary = db.get(Diary, diary_id)
    label_order = access.diary_label_keys(db, diary_id)
    if do_photos and (diary.photo_source or "immich") == "none":
        raise RuntimeError(f"'{diary.name}' 일기장은 사진 없이 글만 쓰는 일기장이에요. 사진 붙이기를 끄고 제목만 채울 수 있어요.")
    if do_photos and not diary.photos_on:
        raise RuntimeError(f"'{diary.name}' 일기장은 사진을 붙이지 않도록 설정되어 있습니다.")
    report["diary"] = diary.name

    entries = db.scalars(
        select(DiaryEntry).where(DiaryEntry.kind != "growth_only",
                                 DiaryEntry.entry_date >= start,
                                 DiaryEntry.entry_date <= end,
                                 DiaryEntry.diary_id == diary_id,   # Only this diary's entries (so photos are not attached to entries of other diaries)
                                 access.can_edit_cond(user))        # Only touch entries I can edit
        .order_by(DiaryEntry.entry_date, DiaryEntry.id)
    ).all()
    by_date = {}
    for e in entries:
        by_date.setdefault(e.entry_date, []).append(e)

    events = []
    if do_titles:
        cal_ids = gcal.parse_ids(diary.calendar_ids)          # Only calendars linked to this diary
        if not cal_ids:
            raise RuntimeError(f"'{diary.name}' 일기장에는 구글 캘린더가 연결되어 있지 않아요. 제목 채우기를 끄거나 관리자에게 캘린더 연결을 부탁하세요.")
        r = await gcal.fetch_events(start, end, calendar_ids=cal_ids)
        if r.get("errors"):
            raise RuntimeError("구글 캘린더 오류: " + "; ".join(r["errors"]))
        events = r.get("items", [])

    client, pid = None, None
    use_drive = diary.photo_source == "gdrive"
    if do_photos and use_drive:
        await drive_index.ensure_synced(db, diary)              # Google Drive folder diary: pick from the stored file list
    elif do_photos:
        client = immich_scope.client_for_diary(db, diary.id)     # Own-Immich diary: use that Immich
        people = await client.people()
        person = (diary.default_person or "").strip()          # Default person of the diary (empty: all photos)
        pid = ([p["id"] for p in people if p.get("name") == person][:1] or None) if person else None

    # New entries are written by the user who ran it, in the diary chosen above
    # Only use Google events starting with this diary's labels (e.g. 'Meeting/…' for a work diary)
    events = gcal.classify_events(events, label_order, diary.gcal_mode)

    # Fetch all Immich photo candidates for every day before writing anything.
    # (It used to insert a day → wait for Immich → insert the next day, holding the DB write lock for a whole month.
    # Meanwhile other writes such as session keep-alive or saving an entry could wait 5 s and fail with 'database is locked'.)
    prefetched: dict[date, tuple[list, list]] = {}
    if do_photos and not use_drive:
        pd = start
        while pd <= end:
            if overwrite or not any(x.photos for x in by_date.get(pd, [])):
                pa = await _photos_for_day(client, pd, pid)
                pv = await _videos_for_day(client, pd, pid) if videos else []
                prefetched[pd] = (pa, pv)
            pd += timedelta(days=1)

    d = start
    while d <= end:
        group = by_date.get(d, [])
        day_iso = d.isoformat()
        created_now = False

        # 1) Photo candidates (queried from Immich whether or not an entry exists)
        assets, vids = [], []
        if do_photos:
            has_photo = any(x.photos for x in group)
            if overwrite or not has_photo:
                if use_drive:
                    assets = [drive_index.as_asset(m) for m in drive_index.find(db, diary_id, d, d, videos=False)]
                    vids = [drive_index.as_asset(m) for m in drive_index.find(db, diary_id, d, d, videos=True)
                            if drive_index.video_ok(m.duration)] if videos else []
                else:
                    assets, vids = prefetched.get(d, ([], []))
                # Do not take photos/videos that are only attached to someone else's private entries (only what I can see)
                # Own-Immich diary: judge by that diary's photo search permission (otherwise the default Immich permission applies and you get 0 photos)
                ok_ids = access.allowed_assets(db, user, [a.get("id") for a in assets + vids],
                                               diary.id if diary.photo_source == access.OWN_IMMICH else None)
                assets = [a for a in assets if a.get("id") in ok_ids]
                vids = [a for a in vids if a.get("id") in ok_ids][:MAX_AUTO_VIDEOS]

        # 2) Get the entry: use it if it exists, otherwise create one only if there are photos
        target = group[0] if group else None
        if target is None:
            if not assets and not vids:
                d += timedelta(days=1)
                continue
            dd = (d - diary.dday_base).days if diary.dday_base else None
            target = DiaryEntry(entry_date=d, title=None, text="", kind="diary", audience="diary",
                                d_day=dd if dd is not None and dd >= 0 else None, created_by=user.id, diary_id=diary_id)
            db.add(target)
            db.flush()
            created_now = True
            report["created"] += 1

        # 3) Add photos
        if assets or vids:
            chosen = [(a["id"], "IMAGE", None, a) for a in _pick_spread(assets)]
            chosen += [(v["id"], "VIDEO", v.get("duration_sec") if use_drive else ImmichClient.duration_seconds(v), v) for v in vids]
            if overwrite:
                for p in list(target.photos):
                    db.delete(p)
                db.flush()
            for order, (aid, kind, dur, src) in enumerate(chosen):
                db.add(EntryPhoto(entry_id=target.id, immich_asset_id=aid, display_order=order,
                                  media_type=kind, duration=dur,
                                  checksum=src.get("checksum") or None,             # File fingerprint (to find it again if the ID changes)
                                  file_name=(src.get("originalFileName") or "")[:255] or None))
            report["photos"] += 1

        # 4) Title/labels: fill from Google events only for newly created entries
        if do_titles and created_now:
            label, title = _labels_for_day(events, day_iso, label_order)
            if title:
                target.title = title
                target.categories = label
                report["titles"] += 1

        report["days"] += 1
        d += timedelta(days=1)

    db.commit()
    return report
