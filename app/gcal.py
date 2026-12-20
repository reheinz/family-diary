"""Read-only Google Calendar integration.

- Authenticates with a service account key (JSON) and reads calendar events. (No write access)
- All events are read (server-side only); labels are matched using each diary's own labels.
  e.g. if the family diary's labels are Trip·BD, only 'Trip/Yeosu', 'BD Birthday'; if a work diary's label is Meeting, only 'Meeting/Weekly report'.
- Priority: order of the diary's labels (earlier is higher; smaller priority number is higher)
- Only events matching labels are sent to the client via classify_events() (personal events without labels are never exposed).

Environment variables
  GOOGLE_SA_FILE         service account key file path (default /app/data/google_sa.json)
  GOOGLE_CACHE_SECONDS   server cache time (s), default 21600 (6 h). Use ↻ Refresh on the calendar to see changes immediately
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta
from datetime import time as dtime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from . import vault
from .config import APP_TIMEZONE

SA_FILE = os.environ.get("GOOGLE_SA_FILE", "/app/data/google_sa.json")
CACHE_SECONDS = int(os.environ.get("GOOGLE_CACHE_SECONDS", "21600"))
SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]

_OPEN = r"[\[\(\{<【「]"
_CLOSE = r"[\]\)\}>】」]"
_SEP = r"[:：\-–—_·|/]"
_label_re_cache: dict = {}


def _label_re(keys: tuple[str, ...]):
    """Build a pattern that finds 'the label at the very start of the title' from a label list.
    Allowed: "Trip Yeosu", "Trip: Yeosu", "[Trip] Yeosu", "Trip-Yeosu", "trip Yeosu", "Trip여수", "회의/주간 보고", "[회의] 주간"
    Excluded: "Meeting", "Showcase", "Tripod", "회의록 정리" — where letters follow the label directly
      ("Trip여수", Korean directly after an English label, is still allowed as before)"""
    if keys in _label_re_cache:
        return _label_re_cache[keys]
    alts = []
    for k in sorted(keys, key=len, reverse=True):          # Longer labels first (e.g. 'Minutes' before 'Min')
        tail = r"(?![A-Za-z])" if k[-1:].isascii() and k[-1:].isalnum() else r"(?![A-Za-z0-9가-힣])"
        alts.append(re.escape(k) + tail)
    rx = re.compile(rf"^\s*{_OPEN}?\s*({'|'.join(alts)})\s*{_CLOSE}?\s*{_SEP}?\s*", re.IGNORECASE) if alts else None
    if len(_label_re_cache) > 50:
        _label_re_cache.clear()
    _label_re_cache[keys] = rx
    return rx


def match_label(summary: str, keys) -> tuple[str, str] | None:
    """If the title starts with one of keys: (that label name as is, title without the label). Otherwise None."""
    keys = tuple(k for k in (keys or []) if k)
    rx = _label_re(keys)
    m = rx.match(summary or "") if rx else None
    if not m:
        return None
    canon = {k.lower(): k for k in keys}[m.group(1).lower()]
    clean = (summary or "")[m.end():].strip()
    return canon, (clean or (summary or "").strip())


def strip_label(summary: str, keys) -> str:
    """Remove only the label prefix from the title (unchanged if none)."""
    hit = match_label(summary, keys)
    return hit[1] if hit else (summary or "").strip()


GCAL_MODES = ("prefix", "anywhere", "all")
_any_re_cache: dict = {}


def _label_anywhere(summary: str, keys: list[str]) -> str | None:
    """If a label appears anywhere in the title, that label (earlier labels win). e.g. 'Yeosu trip' → Trip, 'weekly meeting' → Meeting.
    English labels match whole words only (Trip vs Tripod). Korean labels match even with particles attached ('여행을', '회의록' also match 회의)."""
    for k in keys:
        rx = _any_re_cache.get(k)
        if rx is None:
            if k[:1].isascii() and k[:1].isalnum():
                rx = re.compile(r"(?<![A-Za-z])" + re.escape(k) + r"(?![A-Za-z])", re.IGNORECASE)
            else:
                rx = re.compile(re.escape(k), re.IGNORECASE)
            if len(_any_re_cache) > 200:
                _any_re_cache.clear()
            _any_re_cache[k] = rx
        if rx.search(summary or ""):
            return k
    return None


def classify_events(items: list[dict], keys, mode: str = "prefix") -> list[dict]:
    """Pick events matching the diary setting (mode) and fill category, priority and title.
    - prefix  : only events whose title starts with a label ('Trip/ Yeosu' → label Trip, title 'Yeosu')
    - anywhere: events with a label anywhere in the title ('Yeosu trip' → label Trip, title unchanged)
    - all     : all events (label if present, otherwise no category = gray, lowest priority)"""
    keys = [k for k in (keys or []) if k]
    order = {k: i for i, k in enumerate(keys)}
    mode = mode if mode in GCAL_MODES else "prefix"
    out = []
    for ev in items:
        raw = ev.get("raw_title", "")
        hit = match_label(raw, keys)
        if hit:
            cat, clean = hit
        elif mode in ("anywhere", "all"):
            cat, clean = _label_anywhere(raw, keys), raw.strip()
        else:
            cat, clean = None, raw.strip()
        if cat is None and mode != "all":
            continue
        out.append({**ev, "category": cat, "priority": order[cat] if cat else len(keys), "title": clean or raw.strip()})
    out.sort(key=lambda x: (x["start"], x["priority"], x["raw_title"]))
    return out


def sa_ready() -> bool:
    """Whether the service account key file exists"""
    return os.path.isfile(SA_FILE)


def service_account_email() -> str:
    """Service account email to share calendars with (client_email in the key file). Empty string if missing."""
    try:
        return str(json.loads(vault.read_file(SA_FILE)).get("client_email") or "")   # Unseal a sealed key file too
    except Exception:
        return ""


CAL_ID_RE = re.compile(r"^[A-Za-z0-9._%+#\-]+@[A-Za-z0-9.\-]+$")


def parse_ids(text: str | None) -> list[str]:
    """Calendar IDs written in the diary (comma/newline separated). Anything that does not look like an email is dropped."""
    out = []
    for c in re.split(r"[,\s]+", text or ""):
        c = c.strip()
        if c and CAL_ID_RE.match(c) and c not in out:
            out.append(c)
    return out


# ---------------------------------------------------------------- Authentication
_creds = None
_creds_lock = threading.Lock()


def _token_sync() -> str:
    """Get a service account access token. (google-auth is imported only here, so the server still starts without it)"""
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


# ---------------------------------------------------------------- Event conversion
def _parse_dt(raw: str, tz: ZoneInfo) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(tz)


def normalize_event(ev: dict, cal_id: str, tz: ZoneInfo):
    """Convert one Google event to our format (labels not applied yet). None if it has no title or date."""
    summary = (ev.get("summary") or "").strip()
    if not summary:
        return None

    s = ev.get("start") or {}
    e = ev.get("end") or {}
    start_time = end_time = None

    if "date" in s:  # All-day event (the end date is exclusive, so subtract a day)
        start_d = date.fromisoformat(s["date"])
        end_d = date.fromisoformat(e["date"]) - timedelta(days=1) if "date" in e else start_d
        all_day = True
    elif "dateTime" in s:
        sdt = _parse_dt(s["dateTime"], tz)
        edt = _parse_dt(e.get("dateTime") or s["dateTime"], tz)
        start_d, end_d = sdt.date(), edt.date()
        if end_d > start_d and edt.time() == dtime(0, 0):  # Events ending at midnight count up to the previous day
            end_d -= timedelta(days=1)
        start_time, end_time = sdt.strftime("%H:%M"), edt.strftime("%H:%M")
        all_day = False
    else:
        return None

    if end_d < start_d:
        end_d = start_d

    return {
        "id": ev.get("id"),
        "calendar_id": cal_id,
        "title": summary,
        "raw_title": summary,
        "start": start_d.isoformat(),
        "end": end_d.isoformat(),
        "all_day": all_day,
        "start_time": start_time,
        "end_time": end_time,
        "location": (ev.get("location") or "").strip() or None,
    }


# ---------------------------------------------------------------- Fetching
_cache: dict = {}


async def _fetch_one(client: httpx.AsyncClient, token: str, cal_id: str, time_min: str, time_max: str, tz: ZoneInfo):
    """Read all events of one calendar and return (events, error message)."""
    url = f"https://www.googleapis.com/calendar/v3/calendars/{quote(cal_id, safe='')}/events"
    out, page = [], None
    while True:
        params = {
            "timeMin": time_min,
            "timeMax": time_max,
            "singleEvents": "true",  # Expand recurring events into individual dates
            "orderBy": "startTime",
            "maxResults": 250,
            "fields": "nextPageToken,items(id,summary,location,start,end)",
        }
        if page:
            params["pageToken"] = page
        try:
            r = await client.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as exc:
            return out, f"{cal_id}: 구글에 연결하지 못했습니다 ({exc.__class__.__name__})"
        if r.status_code != 200:
            msg = ""
            try:
                msg = (r.json().get("error") or {}).get("message", "")
            except Exception:
                pass
            return out, f"{cal_id}: {r.status_code} {msg}".strip()
        data = r.json()
        for ev in data.get("items", []):
            norm = normalize_event(ev, cal_id, tz)
            if norm:
                out.append(norm)
        page = data.get("nextPageToken")
        if not page:
            return out, None


async def fetch_events(start: date, end: date, force: bool = False, calendar_ids: list[str] | None = None) -> dict:
    """Return all events between start and end (inclusive) from calendar_ids (only calendars linked to that diary). Server-side only.
    Before sending to the client, always filter with classify_events() so only events matching the diary's labels go out."""
    ids = [c for c in (calendar_ids or []) if c]
    if not ids:
        return {"configured": False, "items": [], "errors": [],
                "message": "이 일기장에는 구글 캘린더가 연결되어 있지 않아요."}
    if not sa_ready():
        return {"configured": False, "items": [], "errors": [],
                "message": "구글 캘린더 키 파일이 없어서 일기만 보여요."}

    key = (start.isoformat(), end.isoformat(), tuple(ids))
    now = time.time()
    hit = _cache.get(key)
    if hit and not force and now - hit[0] < CACHE_SECONDS:
        return hit[1]

    tz = ZoneInfo(APP_TIMEZONE)
    time_min = datetime.combine(start, dtime.min, tzinfo=tz).isoformat()
    time_max = datetime.combine(end + timedelta(days=1), dtime.min, tzinfo=tz).isoformat()

    try:
        token = await asyncio.to_thread(_token_sync)
    except Exception as exc:  # Key file errors, missing packages, etc.
        return {"configured": True, "items": [], "errors": [f"구글 인증에 실패했습니다: {exc}"]}

    async with httpx.AsyncClient(timeout=15) as client:
        results = await asyncio.gather(
            *[_fetch_one(client, token, cid, time_min, time_max, tz) for cid in ids]
        )

    items, errors, seen = [], [], set()
    for events, err in results:
        if err:
            errors.append(err)
        for ev in events:
            dup_key = (ev["raw_title"], ev["start"], ev["end"])  # Only once when the same event is in two calendars
            if dup_key in seen:
                continue
            seen.add(dup_key)
            items.append(ev)
    items.sort(key=lambda x: (x["start"], x["raw_title"]))

    result = {"configured": True, "items": items, "errors": errors}
    if not errors:  # Do not cache if there were errors
        if len(_cache) > 100:
            _cache.clear()
        _cache[key] = (now, result)
    return result
