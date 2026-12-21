"""Use a Google Drive folder as a diary's photo source (read-only).

- Authenticates with the same service account key as Google Calendar (GOOGLE_SA_FILE). Enable 'Google Drive API' in the Google Cloud project.
- When the folder owner shares the folder with the service account email as 'Viewer', its photos/videos (including subfolders) can be read.
- Drive cannot search by capture date, so the folder's file list (ID, name, capture time, fingerprint) is stored in our DB (drive_media)
  and date searches run on the DB. The list is refreshed every SYNC_SECONDS (default 6 h) or via ↻ Refresh Drive in the photo picker.
- Entries store photo IDs as 'gd_' + Drive file ID (so they never mix with Immich IDs).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from fastapi import HTTPException

from . import vault
from .config import APP_TIMEZONE

log = logging.getLogger("family.gdrive")

SA_FILE = os.environ.get("GOOGLE_SA_FILE", "/app/data/google_sa.json")
SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
SYNC_SECONDS = int(os.environ.get("GDRIVE_SYNC_SECONDS", "21600"))
API = "https://www.googleapis.com/drive/v3"
PREFIX = "gd_"
FILE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,100}$")
ASSET_RE = re.compile(r"^gd_[A-Za-z0-9_-]{10,70}$")      # So it fits in the entry photo column (80 chars)
FOLDER_MIME = "application/vnd.google-apps.folder"
MAX_FOLDERS = 6000            # At most this many subfolders (guards against accidentally sharing the whole Drive; a Kidsnote backup has ~3 per post)

_creds = None
_creds_lock = threading.Lock()


def is_asset(asset_id: str) -> bool:
    return bool(asset_id) and asset_id.startswith(PREFIX)


def file_id(asset_id: str) -> str:
    return asset_id[len(PREFIX):]


def parse_folder(text: str | None) -> str:
    """Extract the folder ID from a folder link or ID. e.g. https://drive.google.com/drive/folders/1AbC...?usp=sharing → 1AbC..."""
    t = (text or "").strip()
    if not t:
        return ""
    m = re.search(r"/folders/([A-Za-z0-9_-]{10,100})", t) or re.search(r"[?&]id=([A-Za-z0-9_-]{10,100})", t)
    if m:
        return m.group(1)
    return t if FILE_ID_RE.match(t) else ""


def _token_sync() -> str:
    global _creds
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account

    with _creds_lock:
        if _creds is None:
            _creds = service_account.Credentials.from_service_account_info(json.loads(vault.read_file(SA_FILE)), scopes=SCOPES)   # Unseal a sealed key file too
        if not _creds.valid:
            req = Request()
            # When fetching a new token, give up after 15 s if Google does not answer (the default is 120 s, during which all photo/event requests queued up)
            _creds.refresh(lambda *a, **kw: req(*a, **{**kw, "timeout": 15}))
        return _creds.token


async def _token() -> str:
    if not os.path.isfile(SA_FILE):
        raise HTTPException(status_code=503, detail="구글 서비스 계정 키 파일이 없습니다.")
    c = _creds
    if c is not None and c.valid and c.token:      # If the token is still valid, use it directly without a thread (called for every thumbnail)
        return c.token
    try:
        return await asyncio.to_thread(_token_sync)
    except Exception as exc:
        log.warning("Google Drive authentication failed: %r", exc)
        raise HTTPException(status_code=502, detail="구글 드라이브 인증에 실패했습니다.")


def _err(r: httpx.Response) -> str:
    try:
        msg = (r.json().get("error") or {}).get("message", "")
    except Exception:
        msg = ""
    if r.status_code == 404:
        return "폴더나 파일을 찾지 못했어요. 서비스 계정 이메일에 공유했는지 확인해 주세요."
    if r.status_code == 403 and "has not been used" in msg:
        return "구글 클라우드 프로젝트에서 'Google Drive API'를 켜 주세요."
    return f"구글 드라이브 오류(HTTP {r.status_code}) {msg}".strip()


async def _get(client: httpx.AsyncClient, path: str, params: dict) -> dict:
    token = await _token()
    try:
        r = await client.get(API + path, params=params, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"구글 드라이브 연결 실패: {type(exc).__name__}")
    if r.status_code != 200:
        log.warning("Google Drive %s: HTTP %s %s", path, r.status_code, (r.text or "")[:300])
        raise HTTPException(status_code=502, detail=_err(r))
    return r.json()


# ---------------------------------------------------------------- Capture time
_NAME_DT = re.compile(r"(20\d{2}|19\d{2})[-_.]?(\d{2})[-_.]?(\d{2})[ _T-]?(\d{2})?[-_.:]?(\d{2})?[-_.:]?(\d{2})?")


def taken_at(f: dict) -> datetime:
    """Capture time (local time, no timezone): ① photo EXIF ② date in the file name (IMG_20260908_205853) ③ Drive upload time"""
    tz = ZoneInfo(APP_TIMEZONE)
    t = ((f.get("imageMediaMetadata") or {}).get("time") or "").strip()
    if t:
        try:
            return datetime.strptime(t[:19], "%Y:%m:%d %H:%M:%S")
        except ValueError:
            pass
    m = _NAME_DT.search(f.get("name") or "")
    if m:
        try:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            hh, mm, ss = int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0)
            return datetime(y, mo, d, hh if hh < 24 else 0, mm if mm < 60 else 0, ss if ss < 60 else 0)
        except ValueError:
            pass
    hint = f.get("_hint_date")              # Photo date written in a diary exported by a parenting app (HTML)
    if hint:
        return hint
    raw = f.get("createdTime") or f.get("modifiedTime")
    if raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(tz).replace(tzinfo=None)
        except ValueError:
            pass
    return datetime(1970, 1, 1)


# ---------------------------------------------------------------- Folder listing
FILE_FIELDS = ("id,name,mimeType,md5Checksum,sha1Checksum,createdTime,modifiedTime,parents,"
               "imageMediaMetadata(time,width,height),videoMediaMetadata(durationMillis),shortcutDetails(targetId,targetMimeType)")
FIELDS = f"nextPageToken,files({FILE_FIELDS})"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"


def _is_media_mime(m: str) -> bool:
    return (m or "").startswith("image/") or (m or "").startswith("video/")


async def _walk(client: httpx.AsyncClient, folder_id: str):
    """Walk the folder and subfolders → (photos/videos, text files [(ID, name, containing folder)], folder → parent folder, folder → name)"""
    if not FILE_ID_RE.match(folder_id or ""):
        raise HTTPException(status_code=400, detail="구글 드라이브 폴더 링크가 비어 있거나 올바르지 않아요.")
    out: list[dict] = []
    shortcut_files: list[str] = []
    text_files: list[tuple[str, str, str | None]] = []
    parent_of: dict[str, str | None] = {folder_id: None}   # Folder → parent folder (only inside the linked folder)
    names: dict[str, str] = {}                              # Folder → folder name (Kidsnote 'YYYY-MM-DD-title-number' folders)
    todo, seen = [folder_id], {folder_id}
    # First check the folder itself is visible (report here if it is not shared)
    await _get(client, f"/files/{folder_id}", {"fields": "id,mimeType", "supportsAllDrives": "true"})
    while todo:
        batch, todo = todo[:40], todo[40:]           # Query 40 folders at a time
        q = "(" + " or ".join(f"'{fid}' in parents" for fid in batch) + ") and trashed = false and " \
            "(mimeType = '" + FOLDER_MIME + "' or mimeType = '" + SHORTCUT_MIME + "'" \
            " or mimeType contains 'image/' or mimeType contains 'video/' or mimeType = 'text/html'" \
            " or (mimeType = 'text/plain' and (name contains 'desc' or name = 'text.txt' or name = 'note.txt')))"
        page = None
        while True:
            params = {"q": q, "fields": FIELDS, "pageSize": 1000, "supportsAllDrives": "true",
                      "includeItemsFromAllDrives": "true", "corpora": "allDrives"}
            if page:
                params["pageToken"] = page
            data = await _get(client, "/files", params)
            for f in data.get("files", []):
                mt = f.get("mimeType")
                parent = (f.get("parents") or [None])[0]
                if mt == SHORTCUT_MIME:
                    # Shortcuts: follow those pointing to folders; fetch the target separately for those pointing to photos/videos
                    sd = f.get("shortcutDetails") or {}
                    tid, tmt = sd.get("targetId"), sd.get("targetMimeType")
                    if not tid or not FILE_ID_RE.match(tid):
                        continue
                    if tmt == FOLDER_MIME:
                        if tid not in seen and len(seen) < MAX_FOLDERS:
                            seen.add(tid)
                            todo.append(tid)
                            parent_of[tid] = parent
                            names[tid] = f.get("name") or ""
                    elif _is_media_mime(tmt):
                        shortcut_files.append(tid)
                elif mt == FOLDER_MIME:
                    if f["id"] not in seen and len(seen) < MAX_FOLDERS:
                        seen.add(f["id"])
                        todo.append(f["id"])
                        parent_of[f["id"]] = parent
                        names[f["id"]] = f.get("name") or ""
                elif mt in ("text/html", "text/plain"):
                    text_files.append((f["id"], f.get("name") or "", parent))
                elif _is_media_mime(mt):
                    out.append(f)
            page = data.get("nextPageToken")
            if not page:
                break
    # Target of a photo shortcut (skipped if the target is not shared with the service account)
    have = {f["id"] for f in out}
    for tid in dict.fromkeys(shortcut_files):
        if tid in have:
            continue
        try:
            f = await _get(client, f"/files/{tid}", {"fields": FILE_FIELDS, "supportsAllDrives": "true"})
        except HTTPException:
            continue
        if _is_media_mime(f.get("mimeType")):
            out.append(f)
            have.add(tid)
    if len(seen) >= MAX_FOLDERS:
        log.warning("Google Drive folder %s: stopped at %d subfolders; some photos may be missing", folder_id, MAX_FOLDERS)
    return out, text_files, parent_of, names


def _pick_exports(text_files: list, txt_only: bool = False) -> list:
    """Pick only the export files to fetch per folder: skip HTML if TXT exists, and skip '_asc' if a '_desc' with the same name exists
    (avoids fetching identical content several times → faster listing)."""
    by_folder: dict = {}
    for fid, name, folder in text_files:
        if name.lower() in KN_TEXT_NAMES:          # Kidsnote post bodies are not parenting app exports
            continue
        by_folder.setdefault(folder, []).append((fid, name, folder))
    out = []
    for files in by_folder.values():
        txts = [f for f in files if f[1].lower().endswith(".txt")]
        pool = txts if (txts or txt_only) else files
        names = {f[1].lower() for f in pool}
        for f in pool:
            low = f[1].lower()
            if "_asc." in low and low.replace("_asc.", "_desc.") in names:
                continue
            out.append(f)
    return out


async def _download_text(client: httpx.AsyncClient, fid: str) -> str | None:
    token = await _token()
    try:
        r = await client.get(f"{API}/files/{fid}", params={"alt": "media", "supportsAllDrives": "true"},
                             headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        return None
    if r.status_code != 200 or len(r.content) > 5_000_000:
        return None
    return r.content.decode("utf-8", "replace")


def _nearest(parent: str | None, parent_of: dict, table: dict, key: str):
    """table[folder][key] of the nearest ancestor folder (including the folder itself)"""
    p = parent
    for _ in range(50):
        if p is None:
            return None
        hit = table.get(p, {}).get(key)
        if hit is not None:
            return hit
        if p not in parent_of:
            return None
        p = parent_of[p]
    return None


async def list_folder_media(folder_id: str) -> list[dict]:
    """Fetch all photos/videos of the folder and its subfolders."""
    async with httpx.AsyncClient(timeout=30) as client:
        out, text_files, parent_of, names = await _walk(client, folder_id)
        # Diaries exported by parenting apps (BabyTime etc., HTML/TXT): read 'date → photo file names of that day' to date photos without capture info
        # An export file only dates photos in its own folder and below (so the same names in other months' / other children's exports do not mix)
        hints: dict[str | None, dict[str, datetime]] = {}
        for hid, _name, hfolder in _pick_exports(text_files)[:600]:
            text = await _download_text(client, hid)
            if text is None:
                continue
            bucket = hints.setdefault(hfolder, {})
            for name, d in export_photo_dates(text).items():
                bucket.setdefault(name, d)
        if hints:
            for f in out:
                d = _nearest((f.get("parents") or [None])[0], parent_of, hints, f.get("name") or "")
                if d is not None:
                    f["_hint_date"] = d
        # Kidsnote backup folders ('2021-06-25-title-number/photos/001.jpg'): files without capture info get the post date
        # (12:00, 1 s apart in file order), like the NAS Kidsnote import
        posts = _kidsnote_folders(names)
        if posts:
            for fid, fl in _files_by_post(out, posts, parent_of, names).items():
                noon = datetime.combine(posts[fid]["date"], datetime.min.time()).replace(hour=12)
                for k, f in enumerate(fl):
                    if not f.get("_hint_date"):
                        f["_hint_date"] = noon + timedelta(seconds=k)
    return out


# ---------------------------------------------------------------- Kidsnote backup (uploaded to the diary's Drive folder)
KN_TEXT_NAMES = ("text.txt", "note.txt")


def _kidsnote_folders(names: dict) -> dict:
    """Folder ID → {date, name, title} for folders named like a Kidsnote post ('2021-06-25-title-511008951')."""
    from . import kidsnote
    posts = {}
    for fid, raw in names.items():
        name = kidsnote.decode_name(raw or "")
        m = kidsnote._DIR_RE.match(name)
        if not m:
            continue
        try:
            day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        title = re.sub(r"[-_ ]+\d{6,}$", "", m.group(4).strip()).strip(" -_")
        posts[fid] = {"date": day, "name": name, "title": title[:200]}
    return posts


def _files_by_post(media: list, posts: dict, parent_of: dict, names: dict) -> dict:
    """Post folder ID → its photos/videos (in the post folder itself or its photos/ · videos/ subfolders), in file order."""
    from . import kidsnote
    groups: dict[str, list] = {}
    for f in media:
        p = (f.get("parents") or [None])[0]
        rank = 0
        if p not in posts and p in parent_of and kidsnote.decode_name(names.get(p, "")).lower() in ("photos", "videos"):
            rank = 1 if names.get(p, "").lower() == "photos" else 2
            p = parent_of.get(p)
        if p in posts:
            groups.setdefault(p, []).append((rank, f.get("name") or "", f))
    return {fid: [f for _, _, f in sorted(items, key=lambda x: (x[0], x[1]))] for fid, items in groups.items()}


async def kidsnote_posts(folder_id: str) -> list[dict]:
    """Kidsnote backup folders inside the linked Drive folder → one item per post:
    {key, date, title, kind, label, kind_name, files, text_id}. Text is not downloaded here (see download_texts)."""
    from . import kidsnote
    async with httpx.AsyncClient(timeout=30) as client:
        media, text_files, parent_of, names = await _walk(client, folder_id)
    posts = _kidsnote_folders(names)
    files = _files_by_post(media, posts, parent_of, names)
    texts = {}
    for tid, name, parent in text_files:
        if name.lower() in KN_TEXT_NAMES and parent in posts:
            texts.setdefault(parent, tid)
    out = []
    for fid, info in posts.items():
        if fid not in files and fid not in texts:
            continue                       # Empty folder (or not a post)
        chain, p = [], parent_of.get(fid)
        for _ in range(10):
            if p is None:
                break
            chain.append(kidsnote.decode_name(names.get(p, "")))
            p = parent_of.get(p)
        kind = kidsnote._kind_of(list(reversed(chain)))
        out.append({"key": f"{kind}:{info['name']}", "date": info["date"], "title": info["title"], "kind": kind,
                    "label": kidsnote.LABELS[kind], "kind_name": kidsnote.KIND_NAMES[kind],
                    "files": files.get(fid, []), "text_id": texts.get(fid)})
    out.sort(key=lambda x: (x["date"], x["kind"], x["key"]))
    return out


async def download_texts(ids: list[str], concurrency: int = 8) -> dict[str, str]:
    """Download several small text files at once (Kidsnote post bodies). Failed ones are left out."""
    sem = asyncio.Semaphore(concurrency)
    out: dict[str, str] = {}
    async with httpx.AsyncClient(timeout=30) as client:
        async def one(fid):
            async with sem:
                t = await _download_text(client, fid)
                if t is not None:
                    out[fid] = t.lstrip("\ufeff").strip()
        await asyncio.gather(*(one(i) for i in ids))
    return out


async def is_inside(folder_id: str, root_id: str) -> bool:
    """Whether folder_id is root_id itself or below it (a subfolder). Used to reject folders outside the one linked to the diary (set by the admin)."""
    if not FILE_ID_RE.match(folder_id or "") or not FILE_ID_RE.match(root_id or ""):
        return False
    if folder_id == root_id:
        return True
    cur = folder_id
    async with httpx.AsyncClient(timeout=20) as client:
        for _ in range(30):
            try:
                f = await _get(client, f"/files/{cur}", {"fields": "id,parents", "supportsAllDrives": "true"})
            except HTTPException:
                return False
            parents = f.get("parents") or []
            if not parents:
                return False
            if root_id in parents:
                return True
            cur = parents[0]
    return False


# ---------------------------------------------------------------- BabyTime diary import
_BT_MEASURE = re.compile(r"^(height|weight|head)\s*:\s*([\d.]+)\s*\(?\s*([a-zA-Z]*)\s*\)?\s*$", re.IGNORECASE)
_BT_MEDIA = re.compile(r"(?:images|videos?|movies?)\s*:\s*([^\s,]+\.(?:jpe?g|png|gif|heic|webp|mp4|mov|m4v))", re.IGNORECASE)
_BT_UNIT = {"height": "cm", "weight": "kg", "head": "cm"}


def parse_babytime_txt(text: str) -> list[dict]:
    """BabyTime 'diary_…_desc.txt' → [{day, date, content, measures, images}] (dates in file order)"""
    out = []
    for block in re.split(r"^=+\s*$", text.replace("\r\n", "\n"), flags=re.MULTILINE):
        m_date = re.search(r"^date:\s*(\d{4})-(\d{2})-(\d{2})\s*$", block, re.MULTILINE)
        if not m_date:
            continue
        try:
            d = date(int(m_date.group(1)), int(m_date.group(2)), int(m_date.group(3)))
        except ValueError:
            continue
        m_day = re.search(r"^day:\s*(-?\d+)\s*$", block, re.MULTILINE)
        lines = block.split("\n")
        content, measures, images, in_content = [], [], [], False
        for ln in lines:
            s = ln.rstrip()
            if re.match(r"^content:\s*$", s):
                in_content = True
                continue
            mm = _BT_MEASURE.match(s.strip())
            if mm:
                metric = mm.group(1).lower()
                try:
                    measures.append({"metric": metric, "value": float(mm.group(2)),
                                     "unit": (mm.group(3) or _BT_UNIT[metric]).lower()})
                except ValueError:
                    pass
                continue
            if _BT_MEDIA.search(s):
                images += _BT_MEDIA.findall(s)
                continue
            if in_content:
                content.append(s)
        body = "\n".join(content).strip()
        out.append({"day": int(m_day.group(1)) if m_day else None, "date": d, "content": body,
                    "measures": measures, "images": list(dict.fromkeys(images))})
    return out


async def babytime_exports(folder_id: str) -> list[dict]:
    """Read all BabyTime diaries (TXT) in the linked folder and pair each day's entry with the Drive files of its photos.
    Photos are only looked up in the folder containing that TXT and below (so other months / other children do not mix)."""
    async with httpx.AsyncClient(timeout=30) as client:
        media, text_files, parent_of, _names = await _walk(client, folder_id)
        by_folder: dict[str | None, dict[str, dict]] = {}   # Folder containing photos → name → file
        for f in media:
            by_folder.setdefault((f.get("parents") or [None])[0], {})[f.get("name") or ""] = f
        # Folder → all photos below it (name → file): each export folder only gets its own photos
        def media_under(folder):
            found = {}
            for f in media:
                p = (f.get("parents") or [None])[0]
                for _ in range(50):
                    if p == folder:
                        found.setdefault(f.get("name") or "", f)
                        break
                    if p is None or p not in parent_of:
                        break
                    p = parent_of[p]
            return found
        entries: dict[tuple, dict] = {}
        cache: dict = {}
        for fid, name, folder in _pick_exports(text_files, txt_only=True):
            text = await _download_text(client, fid)
            if not text:
                continue
            if folder not in cache:
                cache[folder] = media_under(folder)
            pool = cache[folder]
            for e in parse_babytime_txt(text):
                key = (folder, e["date"])
                if key in entries:                         # Only once if the same content exists again (desc vs asc)
                    continue
                e["files"] = [pool[n] for n in e["images"] if n in pool]
                e["missing"] = [n for n in e["images"] if n not in pool]
                entries[key] = e
    # If the same date appears in several export folders, join the texts
    merged: dict[date, dict] = {}
    for (_folder, d), e in sorted(entries.items(), key=lambda kv: kv[0][1]):
        if d in merged:
            m = merged[d]
            if e["content"] and e["content"] not in m["content"]:
                m["content"] = (m["content"] + "\n\n" + e["content"]).strip()
            m["measures"] += [x for x in e["measures"] if x["metric"] not in {y["metric"] for y in m["measures"]}]
            m["files"] += [f for f in e["files"] if f["id"] not in {x["id"] for x in m["files"]}]
            m["missing"] += e["missing"]
        else:
            merged[d] = e
    return [merged[d] for d in sorted(merged)]


_EXPORT_TOKEN = re.compile(
    r"(?P<date>(?P<mon>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (?P<day>\d{1,2}), (?P<year>\d{4}))"
    r"|(?P<kdate>(?P<ky>\d{4})[.\-/년]\s*(?P<km>\d{1,2})[.\-/월]\s*(?P<kd>\d{1,2})일?)"
    r"|(?:src|href)=[\"'](?:[^\"']*/)?(?P<img>[^\"'/]+\.(?:jpe?g|png|gif|heic|webp|mp4|mov|m4v))[\"']"
    r"|images:\s*(?:[^\s,]*/)?(?P<timg>[^\s,/]+\.(?:jpe?g|png|gif|heic|webp|mp4|mov|m4v))",
    re.IGNORECASE)
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def export_photo_dates(html: str) -> dict[str, datetime]:
    """Extract 'photo file name → date of the entry it is attached to' from an exported diary HTML.
    When a date (Jan 02, 2022 / 2022.01.02 / 2022년 1월 2일) appears, the photos after it get that date.
    Photos of the same day are placed at noon, 1 s apart in attachment order (to keep the order)."""
    out: dict[str, datetime] = {}
    cur: date | None = None
    n = 0
    for m in _EXPORT_TOKEN.finditer(html):
        try:
            if m.group("date"):
                cur = date(int(m.group("year")), _MONTHS[m.group("mon")[:3].lower()], int(m.group("day")))
                n = 0
                continue
            if m.group("kdate"):
                cur = date(int(m.group("ky")), int(m.group("km")), int(m.group("kd")))
                n = 0
                continue
        except (ValueError, KeyError):
            continue
        name = m.group("img") or m.group("timg")
        if name and cur is not None and name not in out:
            out[name] = datetime(cur.year, cur.month, cur.day, 12, 0, 0) + timedelta(seconds=n)
            n += 1
    return out


def sha1_b64(f: dict) -> str | None:
    """Drive's SHA-1 (hex) converted to Immich's format (base64). The same file gives the same value on Drive, Immich or any account."""
    hx = (f.get("sha1Checksum") or "").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{40}", hx):
        return None
    import base64
    return base64.b64encode(bytes.fromhex(hx)).decode()


def media_row(f: dict) -> dict:
    is_video = (f.get("mimeType") or "").startswith("video/")
    dur_ms = (f.get("videoMediaMetadata") or {}).get("durationMillis")
    try:
        dur = round(int(dur_ms) / 1000, 1) if dur_ms is not None else None
    except (TypeError, ValueError):
        dur = None
    t = taken_at(f)
    return {"file_id": f["id"], "name": (f.get("name") or "")[:255], "mime": (f.get("mimeType") or "")[:80],
            "md5": f.get("md5Checksum") or None, "sha1": sha1_b64(f), "taken_at": t, "taken_day": t.date(),
            "is_video": is_video, "duration": dur}


# ---------------------------------------------------------------- Preview · original
_thumb_links: dict[str, tuple[float, str | None]] = {}
_SHARED: httpx.AsyncClient | None = None


def _shared_client() -> httpx.AsyncClient:
    """Shared connection pool for previews (up to 16 at once; the rest wait briefly)."""
    global _SHARED
    if _SHARED is None or _SHARED.is_closed:
        _SHARED = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=10.0, pool=20.0),
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=16, keepalive_expiry=30.0),
            follow_redirects=True,
        )
    return _SHARED


async def thumbnail(fid: str, big: bool) -> tuple[bytes, str]:
    """Preview image. Fetch Drive's own preview (thumbnailLink) resized; fall back to the original if missing."""
    try:
        try:
            return await _thumbnail(fid, big)
        except (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError):
            return await _thumbnail(fid, big)    # Retry once if a reused connection had been dropped
    except httpx.HTTPError as exc:               # Dropped or slow connections become 502 (the client retries shortly)
        raise HTTPException(status_code=502, detail=f"구글 드라이브 연결 실패: {type(exc).__name__}")


async def _thumbnail(fid: str, big: bool) -> tuple[bytes, str]:
    now = time.time()
    hit = _thumb_links.get(fid)
    client = _shared_client()             # Previews reuse connections (opening a new connection to Google per photo is slow)
    if not hit or now - hit[0] > 1800:              # Preview URLs expire after a few hours, so remember them for 30 minutes only
        meta = await _get(client, f"/files/{fid}", {"fields": "thumbnailLink,mimeType", "supportsAllDrives": "true"})
        hit = (now, meta.get("thumbnailLink"))
        if len(_thumb_links) > 5000:
            _thumb_links.clear()
        _thumb_links[fid] = hit
    link = hit[1]
    token = await _token()
    if link:
        url = re.sub(r"=s\d+(-[a-z0-9-]+)?$", "", link) + ("=s1600" if big else "=s400")
        r = await client.get(url, headers={"Authorization": f"Bearer {token}"})
        if r.status_code == 200 and r.content:
            return r.content, r.headers.get("content-type", "image/jpeg")
        _thumb_links.pop(fid, None)
    # If there is no preview (rare), send the original photo as is
    r = await client.get(f"{API}/files/{fid}", params={"alt": "media", "supportsAllDrives": "true"},
                         headers={"Authorization": f"Bearer {token}"})
    if r.status_code != 200:
        raise HTTPException(status_code=502, detail=_err(r))
    return r.content, r.headers.get("content-type", "image/jpeg")


async def media_stream(fid: str, range_header: str | None = None):
    """Original (video) stream. Returns (client, response); close both when done."""
    token = await _token()
    client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=300.0), follow_redirects=True)
    headers = {"Authorization": f"Bearer {token}"}
    if range_header:
        headers["Range"] = range_header
    try:
        req = client.build_request("GET", f"{API}/files/{fid}", params={"alt": "media", "supportsAllDrives": "true"},
                                   headers=headers)
        response = await client.send(req, stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        raise HTTPException(status_code=502, detail=f"구글 드라이브 연결 실패: {type(exc).__name__}")
    if response.status_code >= 400 and response.status_code != 416:
        await response.aclose()
        await client.aclose()
        raise HTTPException(status_code=502, detail=f"구글 드라이브 응답 오류(HTTP {response.status_code})")
    return client, response


def service_ready() -> bool:
    return os.path.isfile(SA_FILE)


def day_bounds(d: date) -> tuple[datetime, datetime]:
    return datetime(d.year, d.month, d.day), datetime(d.year, d.month, d.day, 23, 59, 59)
