"""Kidsnote backup import.

Reads a Kidsnote backup folder extracted on the NAS (KIDSNOTE_DIR inside the container, default /import/kidsnote, mounted read-only)
and turns each folder into one entry for that day.

  Kidsnote_album/2021-06-25-Sunshine class birthday party (Younghee)/text.txt, photos/001.jpg …, videos/001.mp4 …
  Kidsnote_report/2021-03-02-Age1 Sunshine2-511008951/text.txt, photos/…

- Date: the date in the folder name. Title: the title part of 'date-title-postnumber' (post number removed). Body: text.txt.
- Label: a single 'Edu' (created in the diary if missing).
- Photos/videos are uploaded to that diary's Immich (Immich returns the existing ID for identical files) and added to the chosen album.
  Original files are never modified. Capture time is kept if present; otherwise (videos etc.) the folder date is given to Immich.
- Korean names broken by unzipping (#Ud587#Ub2d8…) are restored. Files such as Thumbs.db are skipped.
- Photos/videos without location (GPS) can get an admin-specified location (e.g. the daycare) in Immich (originals unchanged).
  Locations with degrees only (truncated values like 37°0'0") are treated as missing.
- A folder already imported is never imported again (entry import_key = 'kidsnote:<folder>').
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import re
import struct
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
from zoneinfo import ZoneInfo

from .config import APP_TIMEZONE

log = logging.getLogger("family.kidsnote")

KIDSNOTE_DIR = os.environ.get("KIDSNOTE_DIR", "/import/kidsnote")
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".3gp"}
# Kidsnote posts are notices from the institution, not daily records, so they share one label (Edu). The post type name is only used in the Immich description.
LABEL = "Edu"
LABELS = {"album": LABEL, "report": LABEL, "notice": LABEL, "other": LABEL}
KIND_NAMES = {"album": "키즈노트 앨범", "report": "키즈노트 알림장", "notice": "키즈노트 공지", "other": "키즈노트"}
_DIR_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[-_ ]?(.*)$")


def decode_name(s: str) -> str:
    """Name broken by unzipping '#Ud587#Ub2d8' → '햇님'"""
    return re.sub(r"#U([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s)


def _kind_of(parts: list[str]) -> str:
    for p in reversed(parts):
        low = p.lower()
        if "album" in low or "앨범" in p:
            return "album"
        if "report" in low or "알림장" in p:
            return "report"
        if "notice" in low or "공지" in p:
            return "notice"
    return "other"


# ---------- Capture time (read only; files are never modified) ----------

def _exif_datetime(path: Path) -> datetime | None:
    """JPEG EXIF capture time (DateTimeOriginal, otherwise DateTime). Timezone unknown, so kept as is (local time)."""
    t = _exif_tiff(path)
    return _tiff_datetime(t) if t else None


def exif_gps(path: Path) -> tuple[float, float] | None:
    """JPEG GPS latitude/longitude (None if missing)"""
    t = _exif_tiff(path)
    return _tiff_gps(t) if t else None


def _exif_tiff(path: Path) -> bytes | None:
    """Extract only the EXIF (TIFF) part from a JPEG."""
    try:
        with open(path, "rb") as f:
            data = f.read(256 * 1024)
    except OSError:
        return None
    if data[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        size = struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker == 0xE1 and data[i + 4:i + 10] == b"Exif\x00\x00":
            return data[i + 10:i + 2 + size]
        if marker in (0xDA, 0xD9):
            return None
        i += 2 + size
    return None


def _tiff_datetime(t: bytes) -> datetime | None:
    try:
        end = "<" if t[:2] == b"II" else ">"
        def u16(o): return struct.unpack(end + "H", t[o:o + 2])[0]
        def u32(o): return struct.unpack(end + "I", t[o:o + 4])[0]
        def ifd(off):
            out = {}
            for k in range(u16(off)):
                e = off + 2 + 12 * k
                out[u16(e)] = (u16(e + 2), u32(e + 4), e + 8)
            return out
        def ascii_(entry):
            typ, cnt, vo = entry
            off = vo if cnt <= 4 else u32(vo)
            return t[off:off + cnt].split(b"\x00")[0].decode("ascii", "ignore")
        ifd0 = ifd(u32(4))
        cand = []
        if 0x8769 in ifd0:
            sub = ifd(u32(ifd0[0x8769][2]))
            if 0x9003 in sub:
                cand.append(ascii_(sub[0x9003]))
        if 0x0132 in ifd0:
            cand.append(ascii_(ifd0[0x0132]))
        for s in cand:
            try:
                dt = datetime.strptime(s.strip()[:19], "%Y:%m:%d %H:%M:%S")
                if dt.year >= 1990:
                    return dt
            except ValueError:
                continue
    except (struct.error, IndexError):
        return None
    return None


def _tiff_gps(t: bytes) -> tuple[float, float] | None:
    try:
        end = "<" if t[:2] == b"II" else ">"
        def u16(o): return struct.unpack(end + "H", t[o:o + 2])[0]
        def u32(o): return struct.unpack(end + "I", t[o:o + 4])[0]
        def ifd(off):
            return {u16(off + 2 + 12 * k): (u16(off + 4 + 12 * k), u32(off + 6 + 12 * k), off + 10 + 12 * k) for k in range(u16(off))}
        ifd0 = ifd(u32(4))
        if 0x8825 not in ifd0:
            return None
        g = ifd(u32(ifd0[0x8825][2]))
        def ref(tag):
            return t[g[tag][2]:g[tag][2] + 1].decode("ascii", "ignore") if tag in g else ""
        def dms(tag):
            off = u32(g[tag][2])
            v = [u32(off + 8 * k) / (u32(off + 8 * k + 4) or 1) for k in range(3)]
            return v[0] + v[1] / 60 + v[2] / 3600
        if 2 not in g or 4 not in g:
            return None
        lat, lon = dms(2), dms(4)
        if ref(1) == "S":
            lat = -lat
        if ref(3) == "W":
            lon = -lon
        if lat == 0 and lon == 0:
            return None
        return lat, lon
    except (struct.error, IndexError, KeyError):
        return None


def gps_broken(g) -> bool:
    """Missing, or degrees only among degrees/minutes/seconds (e.g. 37°0'0", 127°0'0") — treated as a bad value."""
    return g is None or (float(g[0]).is_integer() and float(g[1]).is_integer())


def _mp4_datetime(path: Path) -> datetime | None:
    """Creation time of an MP4/MOV (mvhd, UTC). None if empty (0 = year 1904)."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            head = f.read(512 * 1024)
            tail = b""
            if size > len(head):
                f.seek(max(0, size - 4 * 1024 * 1024))
                tail = f.read()
    except OSError:
        return None
    for buf in (head, tail):
        k = buf.find(b"mvhd")
        if k < 0 or k + 16 > len(buf):
            continue
        ver = buf[k + 4]
        secs = struct.unpack(">Q", buf[k + 8:k + 16])[0] if ver == 1 else struct.unpack(">I", buf[k + 8:k + 12])[0]
        dt = datetime(1904, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=secs)
        if dt.year >= 1990:
            return dt.astimezone(ZoneInfo(APP_TIMEZONE)).replace(tzinfo=None)
        return None
    return None


def captured_at(path: Path, media: str) -> datetime | None:
    return _mp4_datetime(path) if media == "VIDEO" else _exif_datetime(path)


# ---------- Reading folders ----------

def scan(root: str | None = None) -> dict:
    """Read the backup folder and build the list of items to import (changes nothing)."""
    base = Path(root or KIDSNOTE_DIR)
    if not base.is_dir():
        return {"dir": str(base), "exists": False, "items": []}
    items = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames.sort()
        p = Path(dirpath)
        m = _DIR_RE.match(decode_name(p.name))
        if not m:
            continue
        try:
            day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        rel = p.relative_to(base)
        parts = [decode_name(x) for x in rel.parts]
        kind = _kind_of(parts[:-1])
        # Use only the title from the folder name 'date-title-postnumber' (the post number is dropped; the date is enough to find it)
        title = re.sub(r"[-_ ]+\d{6,}$", "", m.group(4).strip()).strip(" -_")
        text = ""
        for name in ("text.txt", "note.txt"):
            if (p / name).is_file():
                try:
                    text = (p / name).read_text(encoding="utf-8-sig", errors="replace").strip()
                except OSError:
                    pass
                break
        media = []
        for sub in ("photos", "videos", "."):
            d = p / sub if sub != "." else p
            if not d.is_dir():
                continue
            for f in sorted(d.iterdir(), key=lambda x: x.name):
                if not f.is_file():
                    continue
                ext = f.suffix.lower()
                mt = "IMAGE" if ext in IMAGE_EXT else "VIDEO" if ext in VIDEO_EXT else None
                if mt is None:
                    continue
                bak = Path(str(f) + "_original")      # Pre-edit original left by exiftool (used only for fingerprint comparison)
                media.append({"path": str(f), "name": f"{sub}/{f.name}" if sub != "." else f.name, "type": mt,
                              "backup": str(bak) if bak.is_file() else None})
        dirnames[:] = [x for x in dirnames if x not in ("photos", "videos")]   # Do not descend into this folder
        if not media and not text:
            continue
        for md in media:          # Used to match the end of Immich's original path: '2021-06-25-title/photos/001.jpg'
            md["tail"] = parts[-1] + "/" + md["name"]
        # Several photos on the same day: files without a time get the folder date from 12:00, 1 s apart (to keep the order)
        noon = datetime(day.year, day.month, day.day, 12, 0, 0)
        for md in media:
            md["folder_date"] = day.isoformat()
        no_date = mismatch = no_gps = 0
        for i, md in enumerate(media):
            g = exif_gps(Path(md["path"])) if md["type"] == "IMAGE" else None
            md["gps"] = None if gps_broken(g) else [round(g[0], 7), round(g[1], 7)]
            if md["gps"] is None:
                no_gps += 1
            cap = captured_at(Path(md["path"]), md["type"])
            md["captured"] = cap.isoformat() if cap else None
            md["when"] = (cap or (noon + timedelta(seconds=i))).isoformat()
            if cap is None:
                no_date += 1
            elif cap.date() != day:
                mismatch += 1
        items.append({
            "key": "/".join(parts), "kind": kind, "label": LABELS[kind], "kind_name": KIND_NAMES[kind], "date": day.isoformat(),
            "title": title[:200], "text": text, "media": media,
            "photos": sum(1 for x in media if x["type"] == "IMAGE"), "videos": sum(1 for x in media if x["type"] == "VIDEO"),
            "no_date": no_date, "mismatch": mismatch, "no_gps": no_gps,
        })
    items.sort(key=lambda x: (x["date"], x["kind"], x["key"]))
    return {"dir": str(base), "exists": True, "items": items}


def sha1_b64(path: str) -> str:
    """File fingerprint computed like Immich (SHA-1, base64)"""
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return base64.b64encode(h.digest()).decode()


def content_hash_bytes(data: bytes, kind: str) -> str | None:
    """Fingerprint of the real photo/video data without metadata.
    Tools like exiftool only change metadata (EXIF, GPS, dates) and leave the image data unchanged,
    so this tells exactly whether an edited file and the original are the same photo.
    JPEG: from the first SOS (FFDA) to the last EOI (FFD9). MP4/MOV: contents of all mdat boxes."""
    h = hashlib.sha1()
    if kind == "IMAGE":
        if data[:2] != b"\xff\xd8":
            return None
        i = 2
        while i + 4 <= len(data):
            if data[i] != 0xFF:
                return None
            marker = data[i + 1]
            if marker == 0xFF:          # Fill bytes
                i += 1
                continue
            if marker == 0xDA:
                end = data.rfind(b"\xff\xd9")
                if end < i:
                    return None
                h.update(data[i:end + 2])
                return h.hexdigest()
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
        return None
    # Video: mdat among top-level boxes
    i, found = 0, False
    while i + 8 <= len(data):
        size = struct.unpack(">I", data[i:i + 4])[0]
        typ = data[i + 4:i + 8]
        hdr = 8
        if size == 1:
            size = struct.unpack(">Q", data[i + 8:i + 16])[0]
            hdr = 16
        elif size == 0:
            size = len(data) - i
        if size < hdr:
            break
        if typ == b"mdat":
            h.update(data[i + hdr:i + size])
            found = True
        i += size
    return h.hexdigest() if found else None


def content_hash(path: str, kind: str) -> str | None:
    try:
        with open(path, "rb") as f:
            return content_hash_bytes(f.read(), kind)
    except OSError:
        return None


def _norm_path(p: str) -> str:
    # The same Korean text can be stored differently (NFC/NFD), so normalize before comparing
    return unicodedata.normalize("NFC", decode_name(p or "")).replace("\\", "/").lower()


def _folder_of(path: str) -> str | None:
    """Kidsnote date folder name in the path ('2021-03-02-title-number'), None if absent"""
    for part in reversed(_norm_path(path).split("/")[:-1]):
        if _DIR_RE.match(part):
            return part
    return None


class Matcher:
    """Find which Immich photo a folder file is (no upload).
    1) same file fingerprint (SHA-1)  2) same file name and same original path ending ('date-title/photos/001.jpg')
    3) same file name and exactly one photo with the same capture time (to the second).  None if not found."""

    def __init__(self, client):
        self.client = client
        self.by_name: dict[str, list] = {}
        self.remote_hash: dict[str, str | None] = {}   # Immich photo ID → real data fingerprint (fetched only once)
        self.by_folder: dict[str, list] = {}          # Results of searching paths for 'YYYY-MM-DD-' (once per date)
        self.path_error: str | None = None
        self.checksum_error: str | None = None     # Reason Immich rejected the fingerprint search (for diagnostics)

    async def _search(self, body: dict) -> list:
        out, page = [], 1
        while page and page <= 50:
            r = (await self.client.request("POST", "/search/metadata", json={**body, "page": page, "size": 1000, "withExif": True})).json()
            a = (r or {}).get("assets") or {}
            out += a.get("items") or []
            page = int(a["nextPage"]) if a.get("nextPage") else None
        return out

    async def _by_checksum(self, checksum: str) -> str | None:
        if self.checksum_error:
            return None
        try:
            hit = await self._search({"checksum": checksum})
            self.checksum_error = ""
            return hit[0]["id"] if hit else None
        except Exception as exc:          # Immich without checksum search: match by name/path/time only (do not ask again)
            self.checksum_error = getattr(exc, "detail", None) or repr(exc)
            return None

    @staticmethod
    def _times(a: dict) -> list[datetime]:
        out = []
        for v in (a.get("localDateTime"), (a.get("exifInfo") or {}).get("dateTimeOriginal"), a.get("fileCreatedAt")):
            if v:
                try:
                    out.append(datetime.fromisoformat(v[:19]))
                except ValueError:
                    pass
        return out

    async def find(self, md: dict, checksum: str) -> tuple[str | None, str]:
        aid = await self._by_checksum(checksum)
        if aid:
            return aid, "지문"
        if md.get("backup"):                # Fingerprint of the original before exiftool edits (when it was uploaded to Immich before editing)
            try:
                bck = sha1_b64(md["backup"])
                aid = await self._by_checksum(bck)
                if aid:
                    return aid, "수정 전 지문"
            except OSError:
                pass
        name = Path(md["path"]).name
        if name not in self.by_name:
            self.by_name[name] = await self._search({"originalFileName": name})
        cands = [a for a in self.by_name[name] if (a.get("originalFileName") or "").lower() == name.lower()]
        tail = "/" + _norm_path(md["tail"])
        same_path = [a for a in cands if _norm_path(a.get("originalPath")).endswith(tail)]
        if len(same_path) == 1:
            return same_path[0]["id"], "경로"
        # Directly by path: photos whose Immich original path contains the folder date ('2021-03-02-') and whose path ends the same
        for a in await self.folder_assets(md):
            if _norm_path(a.get("originalPath")).endswith(tail):
                return a["id"], "경로"
        # The methods below are not certain, so photos that sit in a 'different Kidsnote folder' in Immich are excluded from candidates
        # (so photos from that folder are not attached to this folder's entry by mistake). Only photos without a Kidsnote folder in the path (uploaded directly) remain.
        mine_folder = _norm_path(md["tail"]).split("/")[0]
        loose = [a for a in cands if _folder_of(a.get("originalPath")) in (None, mine_folder)]
        day = (md.get("captured") or md.get("folder_date") or "")[:10]
        days = {d for d in ((md.get("captured") or "")[:10], md.get("folder_date") or "") if d}
        # Same file with different metadata only: among same-day candidates (or if there are 5 or fewer candidates), download originals of similar size and compare real data fingerprints
        try:
            size = os.path.getsize(md["path"])
        except OSError:
            size = None
        pool = [a for a in loose if (a.get("localDateTime") or "")[:10] in days] or (loose if len(loose) <= 5 else [])
        if size and pool:
            limit = 64 * 1024 if md["type"] == "IMAGE" else 512 * 1024
            near = sorted(((abs(int((a.get("exifInfo") or {}).get("fileSizeInByte") or 0) - size), a) for a in pool
                           if (a.get("exifInfo") or {}).get("fileSizeInByte")), key=lambda x: x[0])
            near = [a for dlt, a in near if dlt <= limit][:5]
            if near:
                mine = await asyncio.to_thread(content_hash, md["path"], md["type"])
                if mine:
                    for a in near:
                        if a["id"] not in self.remote_hash:
                            try:
                                r = await self.client.request("GET", f"/assets/{a['id']}/original", timeout=httpx.Timeout(300.0, connect=15.0))
                                self.remote_hash[a["id"]] = await asyncio.to_thread(content_hash_bytes, r.content, md["type"])
                            except Exception:
                                self.remote_hash[a["id"]] = None
                        if self.remote_hash[a["id"]] == mine:
                            return a["id"], "내용 일치"
        cap = datetime.fromisoformat(md["captured"]) if md.get("captured") else None
        if cap:                          # Same capture time to the second (including exact whole-hour offsets caused by timezones)
            same_time = [a for a in loose if any((t - cap).total_seconds() % 3600 == 0 and abs((t - cap).total_seconds()) <= 14 * 3600
                                                 for t in self._times(a))]
            if len(same_time) == 1:
                return same_time[0]["id"], "촬영 시각"
        if day:                          # Same name + exactly one photo on that day (capture date, otherwise the folder date)
            same_day = [a for a in loose if (a.get("localDateTime") or "")[:10] == day]
            if len(same_day) == 1:
                return same_day[0]["id"], "이름·날짜"
        return None, ""

    async def folder_assets(self, md: dict) -> list:
        pre = (md.get("folder_date") or "") + "-"
        if len(pre) < 11 or self.path_error:
            return []
        if pre not in self.by_folder:
            try:
                self.by_folder[pre] = await self._search({"originalPath": pre})
            except Exception as exc:
                self.path_error = getattr(exc, "detail", None) or repr(exc)
                return []
        return self.by_folder[pre]

    async def explain(self, md: dict, checksum: str) -> dict:
        """Data explaining why a file was not found (diagnostics)"""
        name = Path(md["path"]).name
        out = {"file": md["name"], "checksum": checksum, "captured": md.get("captured"), "tail": md.get("tail"),
               "backup": bool(md.get("backup"))}
        try:
            hit = await self._search({"checksum": checksum})
            out["by_checksum"] = [a.get("id") for a in hit]
        except Exception as exc:
            out["checksum_error"] = getattr(exc, "detail", None) or repr(exc)
        try:
            cands = await self._search({"originalFileName": name})
        except Exception as exc:
            out["name_error"] = getattr(exc, "detail", None) or repr(exc)
            cands = []
        exact = [a for a in cands if (a.get("originalFileName") or "").lower() == name.lower()]
        out["by_name_count"] = len(exact)              # Exactly the same name (Immich's name search is a 'contains' search, so filter it)
        out["by_name_contains"] = len(cands)
        cands = exact
        tail = "/" + _norm_path(md.get("tail", ""))
        def brief(a):
            ex = a.get("exifInfo") or {}
            return {"name": a.get("originalFileName"), "path": a.get("originalPath"), "local": a.get("localDateTime"),
                    "taken": ex.get("dateTimeOriginal"), "checksum": a.get("checksum"),
                    "same_path": _norm_path(a.get("originalPath")).endswith(tail)}
        cap = (md.get("captured") or "")[:10]
        near = [a for a in cands if cap and (a.get("localDateTime") or "")[:10] == cap] or cands
        out["candidates"] = [brief(a) for a in near[:8]]
        # Photos taken that day in Immich regardless of name (capture date, otherwise folder date): to see whether it was uploaded under another name
        day = (md.get("captured") or md.get("folder_date") or "")[:10]
        if day:
            try:
                d0 = date.fromisoformat(day)
                that_day = await self._search({"takenAfter": (d0 - timedelta(days=1)).isoformat() + "T15:00:00.000Z",
                                               "takenBefore": d0.isoformat() + "T15:00:00.000Z"})
                out["same_day_count"] = len(that_day)
                out["same_day"] = [brief(a) for a in that_day[:8]]
            except Exception as exc:
                out["same_day_error"] = getattr(exc, "detail", None) or repr(exc)
        pre = (md.get("folder_date") or "") + "-"
        try:
            fa = await self._search({"originalPath": pre})
            out["path_query"] = pre
            out["path_count"] = len(fa)
            same = [a for a in fa if _norm_path(a.get("originalPath")).endswith(tail)]
            out["path_same"] = len(same)
            out["path_list"] = [brief(a) for a in (same or fa)[:8]]
            out["tail_norm"] = tail
        except Exception as exc:
            out["path_error"] = getattr(exc, "detail", None) or repr(exc)
        found, how = await self.find(md, checksum)
        out["result"] = how if found else "못 찾음"
        return out
