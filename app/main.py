import asyncio
import glob
import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import time
import secrets
import httpx
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from fastapi.encoders import jsonable_encoder
from fastapi import FastAPI, Depends, HTTPException, Request, Response, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import select, delete, desc, asc, func, and_, or_, false, literal, String, DateTime, Integer, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Session, selectinload, Mapped, mapped_column
from .config import SESSION_HTTPS_ONLY
from .secret_file import session_secret
from . import settings_store
from . import vault
from . import immich_scope
from . import security
from .database import Base, engine, get_db
from .models import User, DiaryEntry, Measurement, EntryPhoto
from .security import get_current_user, require_write, verify_password, check_csrf, csrf_token
from .security import (client_ip, throttle_check, throttle_record, throttle_clear, DUMMY_HASH,
                       start_session, end_session, end_all_sessions, count_sessions, prune_sessions)
from . import access
from .models import Diary, FamilyGroup, GroupMember, DiaryGroup, DiaryGroupLimit, AdminLog, DiaryLabel, EntryAudience, DiaryChip
from .security import hash_password
from .backfill_service import run_month
from .immich import ImmichClient, MAX_VIDEO_SECONDS
from . import gcal
from . import gdrive, drive_index
from . import kidsnote
from .models import DriveMedia, DriveSync, AppSetting
from zoneinfo import ZoneInfo
from .config import APP_TIMEZONE  # Make sure APP_TIMEZONE is included in the existing import


@asynccontextmanager
async def lifespan(app: FastAPI):
    Path("/app/data").mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(bind=engine)
    access.ensure_schema(engine)      # Add the diary column once if missing
    with Session(engine) as db:       # Clean up expired sessions and old failed-login records
        prune_sessions(db)
        _first_run_admin(db)          # If there are no accounts at all, create admin/admin (must be changed at first login)
        n = settings_store.seal_existing(db)   # First start with FD_DATA_KEY: seal plaintext API keys
    if n:
        log.info("Sealed %d Immich API key(s) (FD_DATA_KEY).", n)
    if vault.seal_file(gcal.SA_FILE):
        log.info("Sealed the Google service account key file (FD_DATA_KEY).")
    log.info("Key sealing: %s", "on (FD_DATA_KEY)" if vault.enabled() else "off (Docker env FD_DATA_KEY not set: API keys stored in plaintext)")
    _mode = settings_store.immich_mode()     # Log the allowed Immich scope once (so it is clear why Immich is off)
    log.info("Allowed Immich scope: %s", {"off": "off (Docker env IMMICH_ALLOWED missing or false)",
                                      "public": "internet https addresses only (IMMICH_ALLOWED=public)",
                                      "all": "unrestricted (IMMICH_ALLOWED=true)"}[_mode])
    async def _startup_jobs():
        await _repair_media_types_quietly()       # Fix video media types
        await _fill_fingerprints_quietly()        # Store fingerprints for photos without one
    repair_task = asyncio.create_task(_startup_jobs())   # Not awaited
    yield
    repair_task.cancel()

def _first_run_admin(db: Session):
    """First install: only when there are no accounts at all, create admin with password admin.
    This account cannot use any other feature until the username and password are changed at first login."""
    if db.scalar(select(func.count()).select_from(User)):
        return
    db.add(User(username="admin", display_name="관리자", role="admin", password_hash=hash_password("admin"),
                is_active=True, must_change_password=True))
    db.commit()
    logging.getLogger("family.app").warning("First install: created admin account admin / admin. Log in and change it right away.")


# Labels differ per diary (diary_labels table). Entries store the chosen label names joined with commas.
def normalize_labels(values, allowed: list[str]):
    """Keep only those within allowed (the diary's labels, in order)."""
    picked = {v for v in (values or []) if isinstance(v, str)}
    return ",".join(k for k in allowed if k in picked)

def labels_out(text):
    # Deleting a label from a diary keeps the text stored in entries (the UI only shows labels of that diary)
    return [k for k in (text or "").split(",") if k]

# API docs (/docs, /redoc, /openapi.json) expose the whole API list without login, so they are disabled
app = FastAPI(title="우리 가족 일기", version="0.1.0", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
log = logging.getLogger("family.app")
# Make our app's info logs visible in the container log too (uvicorn only configures its own loggers)
_fam_log = logging.getLogger("family")
if not _fam_log.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(levelname)s:     %(name)s - %(message)s"))
    _fam_log.addHandler(_h)
    _fam_log.setLevel(logging.INFO)
    _fam_log.propagate = False

# ----- Security headers added to every response -----
# index.html contains inline script/style, so 'unsafe-inline' is still needed.
# The map (ⓘ) is an OpenStreetMap iframe, so frame-src allows only that address.
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self' 'unsafe-inline'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "media-src 'self' blob:",
    "connect-src 'self'",
    "frame-src https://www.openstreetmap.org",
    "frame-ancestors 'none'",          # Prevent other sites from embedding this page (clickjacking protection)
    "base-uri 'self'",
    "form-action 'self'",
    "object-src 'none'",
])
SECURITY_HEADERS = [
    (b"content-security-policy", CSP.encode()),
    (b"x-frame-options", b"DENY"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
]
if SESSION_HTTPS_ONLY:                 # HTTPS deployments only: never connect over HTTP for the next year
    SECURITY_HEADERS.append((b"strict-transport-security", b"max-age=31536000"))


class SecurityHeadersMiddleware:
    """Adds headers only, as pure ASGI, so video streaming is not disturbed."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                have = {k.lower() for k, _ in headers}
                headers += [(k, v) for k, v in SECURITY_HEADERS if k not in have]
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)


app.add_middleware(SecurityHeadersMiddleware)


class TextGZipMiddleware:
    """Gzip only text responses such as the page, translation file and API responses (JSON) (faster first screen on slow networks:
    timeline 1 MB → about 100 KB). Photos, videos and thumbnails are already compressed, and videos use Range requests, so they are left alone."""
    SKIP = ("/thumbnail", "/video", "/original", "/media", "/download", "/backup", "/export")

    def __init__(self, app):
        from starlette.middleware.gzip import GZipMiddleware
        self.app = app
        self.gz = GZipMiddleware(app, minimum_size=1024, compresslevel=6)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            heads = dict(scope.get("headers") or [])
            if b"range" not in heads and not any(s in path for s in self.SKIP) and \
                    (path == "/" or path.startswith("/static/") or path.startswith("/api/") or path in ("/sw.js", "/manifest.json")):
                await self.gz(scope, receive, send)
                return
        await self.app(scope, receive, send)


app.add_middleware(TextGZipMiddleware)


FIELD_KO = {"text": "일기 내용", "title": "제목", "asset_ids": "사진", "tags": "태그", "categories": "라벨",
            "password": "비밀번호", "username": "아이디", "display_name": "표시 이름", "member_ids": "구성원"}


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    """Turn input validation errors into a one-line message the UI can show as is (internal structure is not revealed)."""
    msgs = []
    for e in exc.errors()[:3]:
        names = [str(x) for x in e.get("loc", []) if isinstance(x, str) and x not in ("body", "query", "path")]
        name = FIELD_KO.get(names[-1], f"'{names[-1]}'") if names else "입력 값"     # Treat 'tags.3' and similar as 'tags'
        t = e.get("type", "")
        if t in ("string_too_long", "too_long"):
            limit = (e.get("ctx") or {}).get("max_length")
            msgs.append(f"{name}이(가) 너무 깁니다" + (f" (최대 {limit})" if limit else ""))
        elif t == "missing":
            msgs.append(f"{name}을(를) 입력해 주세요")
        else:
            msgs.append(f"{name} 형식이 올바르지 않습니다")
    return JSONResponse(status_code=422, content={"detail": " / ".join(dict.fromkeys(msgs)) or "입력 값이 올바르지 않습니다."})
app.add_middleware(
    SessionMiddleware,
    secret_key=session_secret(),          # If env is not set, create and use /app/data/.session_secret
    session_cookie="family_session",
    max_age=60 * 60 * 24 * 14,
    same_site="lax",
    https_only=SESSION_HTTPS_ONLY,
)
app.mount("/static", StaticFiles(directory="static"), name="static")


# ----- Input size limits -----
MAX_TEXT = 50_000            # Maximum characters of an entry body
MAX_ASSETS = 200             # Photos/videos that can be attached at once
MAX_PASSWORD_LEN = 256       # Prevent keeping the server busy with very long passwords (argon2 cost)


class LoginInput(BaseModel):
    username: str = Field(max_length=60)
    password: str = Field(max_length=MAX_PASSWORD_LEN)


class AudienceIn(BaseModel):
    mode: str = Field(max_length=10)                         # diary / custom / private
    group_ids: list[int] = Field(default=[], max_length=50)  # Groups chosen when custom (view groups only)


class DiaryInput(BaseModel):
    entry_date: date
    title: str | None = Field(default=None, max_length=200)
    text: str = Field(default="", max_length=MAX_TEXT)
    kind: str = Field(default="diary", max_length=20)
    d_day: int | None = None
    categories: list[str] = Field(default=[], max_length=10)
    tags: list[str] = Field(default=[], max_length=50)
    diary_id: int | None = None      # Empty: the first diary I can write to
    audience: AudienceIn | None = None   # Empty: the diary default
    measurements: dict[str, float | None] | None = Field(default=None, max_length=30)   # Chip values {chip key: value}


class DiaryUpdate(BaseModel):
    entry_date: date | None = None
    title: str | None = Field(default=None, max_length=200)
    text: str | None = Field(default=None, max_length=MAX_TEXT)
    kind: str | None = Field(default=None, max_length=20)
    d_day: int | None = None
    categories: list[str] = Field(default=[], max_length=10)
    tags: list[str] = Field(default=[], max_length=50)
    diary_id: int | None = None      # Only when moving to another diary (author only)
    audience: AudienceIn | None = None   # Only when changing the audience (anyone who can edit)
    measurements: dict[str, float | None] | None = Field(default=None, max_length=30)   # Chip values: only those sent are changed; null deletes


class PhotoAttach(BaseModel):
    asset_ids: list[str] = Field(max_length=MAX_ASSETS)


class Tag(Base):
    """Entry tag names. name_key is lowercased, so 'Trip' and 'trip' are the same tag."""
    __tablename__ = "tags"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    name_key: Mapped[str] = mapped_column(String(80), unique=True, index=True)


class EntryTag(Base):
    """Which tags are attached to which entry (deleted together with the entry)"""
    __tablename__ = "entry_tags"
    __table_args__ = (UniqueConstraint("entry_id", "tag_id", name="uq_entry_tag"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("diary_entries.id", ondelete="CASCADE"), index=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), index=True)


class ImmichTagPush(Base):
    """Record of entry tags attached to Immich photos (one row per entry·photo·tag). Kept to know what to remove when a tag is removed later."""
    __tablename__ = "immich_tag_pushes"
    __table_args__ = (UniqueConstraint("entry_id", "asset_id", "tag_key", name="uq_tag_push"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("diary_entries.id", ondelete="CASCADE"), index=True)
    asset_id: Mapped[str] = mapped_column(String(80), index=True)
    tag_key: Mapped[str] = mapped_column(String(80))
    tag_name: Mapped[str] = mapped_column(String(80))


def tag_clean(value) -> str:
    """Clean up one tag: remove #·%·&·|·commas, spaces become _, max 40 chars (so it never mixes with search syntax)."""
    t = re.sub(r"[#%&|,]", "", str(value or "")).strip()
    t = re.sub(r"\s+", "_", t)
    t = re.sub(r"/{2,}", "/", t).strip("/")
    return t[:40]


def normalize_tags(values) -> list[str]:
    out, seen = [], set()
    for v in values or []:
        t = tag_clean(v)
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out[:20]


def _tags_of(db: Session, entry_ids: list[int]) -> dict[int, list[str]]:
    if not entry_ids:
        return {}
    rows = db.execute(
        select(EntryTag.entry_id, Tag.name)
        .join(Tag, Tag.id == EntryTag.tag_id)
        .where(EntryTag.entry_id.in_(entry_ids))
        .order_by(EntryTag.id)
    ).all()
    out: dict[int, list[str]] = {}
    for eid, name in rows:
        out.setdefault(eid, []).append(name)
    return out


def _set_entry_tags(db: Session, entry_id: int, names) -> None:
    """Replace the entry's tags with the given list (missing tags are created)."""
    names = normalize_tags(names)
    keys = [n.lower() for n in names]
    existing = {t.name_key: t for t in db.scalars(select(Tag).where(Tag.name_key.in_(keys))).all()} if keys else {}
    tags = []
    for n in names:
        t = existing.get(n.lower())
        if t is None:
            t = Tag(name=n, name_key=n.lower())
            db.add(t)
            db.flush()
            existing[n.lower()] = t
        tags.append(t)
    db.execute(delete(EntryTag).where(EntryTag.entry_id == entry_id))
    for t in tags:
        db.add(EntryTag(entry_id=entry_id, tag_id=t.id))


FONT_STEPS = (0, 1, 2, 3, 4)          # Extra small, small, normal, large, extra large
BG_THEMES = ("default", "pink", "sky", "green", "gray", "dark")   # Default, light pink, light blue, light green, gray, dark
CAL_VIEWS = ("cal", "list")           # Initial view when opening the calendar tab: calendar / list


class UserSetting(Base):
    """Per-account UI settings (font size, background). Without a row, defaults apply (normal, default background)."""
    __tablename__ = "user_settings"
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    font_step: Mapped[int] = mapped_column(Integer, default=2)
    bg_theme: Mapped[str] = mapped_column(String(20), default="default")
    cal_view: Mapped[str] = mapped_column(String(10), default="cal", server_default="cal")
    lang: Mapped[str] = mapped_column(String(5), default="", server_default="")      # '' = follow the browser language


LANGS = ("", "ko", "en", "ja", "zh")


class SettingsInput(BaseModel):
    font_step: int
    bg_theme: str
    cal_view: str = "cal"
    lang: str = ""


def settings_out(row):
    if row is None:
        return {"font_step": 2, "bg_theme": "default", "cal_view": "cal", "lang": ""}
    step = row.font_step if row.font_step in FONT_STEPS else 2
    theme = row.bg_theme if row.bg_theme in BG_THEMES else "default"
    view = row.cal_view if row.cal_view in CAL_VIEWS else "cal"
    lang = row.lang if (row.lang or "") in LANGS else ""
    return {"font_step": step, "bg_theme": theme, "cal_view": view, "lang": lang or ""}


UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")


def _valid_asset(a: str) -> bool:
    """Photo ID: Immich (UUID) or Google Drive ('gd_' + file ID)"""
    return bool(UUID_RE.match(a) or gdrive.ASSET_RE.match(a))


# Always revalidate the page file (so an updated index.html is not kept as an old copy in the browser)
NO_CACHE = {"Cache-Control": "no-cache"}


def _if_none_match(request: Request, etag: str) -> bool:
    inm = request.headers.get("if-none-match") or ""
    return any(t.strip().removeprefix("W/") == etag for t in inm.split(","))


_FILE_ETAGS: dict = {}


def _file_etag(path: str) -> str:
    """Fingerprint (ETag) of the file content. Changes when the file changes (deploy). Not re-read while mtime and size are unchanged."""
    st = os.stat(path)
    key = (st.st_mtime_ns, st.st_size)
    hit = _FILE_ETAGS.get(path)
    if hit and hit[0] == key:
        return hit[1]
    with open(path, "rb") as f:
        etag = '"' + hashlib.sha256(f.read()).hexdigest()[:24] + '"'
    _FILE_ETAGS[path] = (key, etag)
    return etag


def _cached_file(request: Request, path: str, media_type: str | None = None):
    """Page file: if the fingerprint matches the browser's copy, send only 304 (about 0.3 KB, no body). Otherwise send the new file."""
    etag = _file_etag(path)
    headers = {**NO_CACHE, "ETag": etag}
    if _if_none_match(request, etag):
        return Response(status_code=304, headers=headers)
    return FileResponse(path, media_type=media_type, headers=headers)


PRIVATE_REVALIDATE = "private, no-cache"     # Kept on this device only and revalidated on every use (the server checks permissions every time)


def _json_cached(request: Request, payload) -> Response:
    """List responses (JSON): attach a content fingerprint (ETag) and send only 304 if it matches the browser's copy.
    Permission checks and list building still run on the server every time; only the body is not resent when the result is the same.
    On logout, Clear-Site-Data also removes the copies on this device."""
    body = json.dumps(jsonable_encoder(payload), ensure_ascii=False, separators=(",", ":")).encode()
    etag = '"' + hashlib.sha256(body).hexdigest()[:24] + '"'
    headers = {"ETag": etag, "Cache-Control": PRIVATE_REVALIDATE}
    if _if_none_match(request, etag):
        return Response(status_code=304, headers=headers)
    return Response(body, media_type="application/json", headers=headers)


@app.get("/")
def home(request: Request):
    return _cached_file(request, "static/index.html")


@app.get("/health")
def health():
    return {"status": "ok", "service": "family-diary"}


@app.get("/api/auth/csrf")
def get_csrf(response: Response):
    token = csrf_token()
    response.set_cookie(
        "family_csrf",
        token,
        httponly=False,
        secure=SESSION_HTTPS_ONLY,
        samesite="lax",
        max_age=60 * 60 * 24,
    )
    return {"csrf_token": token}


# ----- Login -----
# Failed-attempt limits and login records live in security.py (stored in the DB, so they survive restarts).

@app.post("/api/auth/login")
def login(payload: LoginInput, request: Request, db: Session = Depends(get_db)):
    uname = payload.username.strip()
    ulow, ip = uname.lower()[:60], client_ip(request)
    pair_key, ip_key, user_key = f"up:{ulow}|{ip}", f"ip:{ip}", f"u:{ulow}"
    throttle_check(db, pair_key, ip_key, user_key)        # If the user must wait, do not even check the password
    user = db.scalar(select(User).where(User.username == uname))
    ok = verify_password(payload.password, user.password_hash if user else DUMMY_HASH)
    if not user or not user.is_active or not ok:
        throttle_record(db, [pair_key, ip_key, user_key])
        raise HTTPException(status_code=401, detail="아이디 또는 비밀번호가 올바르지 않습니다.")
    throttle_clear(db, pair_key)
    start_session(request, db, user)
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "must_change_password": bool(user.must_change_password),
    }


class PasswordChangeInput(BaseModel):
    current_password: str = Field(max_length=MAX_PASSWORD_LEN)
    new_password: str = Field(max_length=MAX_PASSWORD_LEN)
    new_username: str | None = Field(default=None, max_length=60)   # The username can be changed only during first-time setup


@app.post("/api/auth/change-password")
def change_password(payload: PasswordChangeInput, request: Request, _=Depends(check_csrf),
                    user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Change my password. The initially installed admin can also change the username here.
    Changing it ends logins on all other devices (this device stays logged in)."""
    bkey = f"pw:{user.id}"
    throttle_check(db, bkey)
    if not verify_password(payload.current_password, user.password_hash):
        throttle_record(db, [bkey])
        raise HTTPException(status_code=403, detail="지금 비밀번호가 맞지 않습니다.")
    throttle_clear(db, bkey)
    new = payload.new_password
    if len(new) < MIN_PASSWORD:
        raise HTTPException(status_code=400, detail=f"새 비밀번호는 {MIN_PASSWORD}자 이상이어야 합니다.")
    if new == payload.current_password or new.lower() in ("admin", "password", "12345678", user.username.lower()):
        raise HTTPException(status_code=400, detail="지금 비밀번호나 아이디와 다른, 추측하기 어려운 비밀번호를 써 주세요.")
    changes = ["비밀번호"]
    if user.must_change_password and payload.new_username is not None:
        uname = payload.new_username.strip()
        if uname != user.username:
            if not USERNAME_RE.match(uname):
                raise HTTPException(status_code=400, detail="아이디는 영문·숫자와 . _ - 만 써서 3자 이상으로 입력해 주세요.")
            if db.scalar(select(User).where(User.username == uname)):
                raise HTTPException(status_code=400, detail="이미 있는 아이디입니다.")
            changes.append(f"아이디 {user.username} → {uname}")
            user.username = uname
    user.password_hash = hash_password(new)
    user.must_change_password = False
    # End sessions on other devices (this device starts a new one)
    end_all_sessions(db, user.id)
    access.log_admin(db, user.username, "내 계정 바꾸기", ", ".join(changes))
    db.commit()
    request.session.clear()
    start_session(request, db, user)
    return {"ok": True, "username": user.username}


@app.get("/api/auth/session")
def session_status(request: Request, user: User = Depends(get_current_user)):
    """Seconds left until admin auto-logout (this request itself does not count as 'activity'). null for non-admins."""
    if user.role != "admin":
        return {"idle_left": None}
    left = security.ADMIN_IDLE - (datetime.utcnow() - request.state.session_seen)
    return {"idle_left": max(0, int(left.total_seconds())), "idle_limit": int(security.ADMIN_IDLE.total_seconds())}


@app.post("/api/auth/extend")
def session_extend(_=Depends(check_csrf), user: User = Depends(get_current_user)):
    """'Extend' button: the request itself refreshes the server record (get_current_user)."""
    return {"ok": True, "idle_left": int(security.ADMIN_IDLE.total_seconds()) if user.role == "admin" else None}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, _=Depends(check_csrf), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Log out this device only (the server record is deleted too, so a copied cookie can no longer be used)"""
    end_session(request, db)
    response.headers["Clear-Site-Data"] = '"cache"'      # Also clear cached photos on this device (for shared tablets)
    return {"ok": True}


@app.post("/api/auth/logout-all")
def logout_all(request: Request, _=Depends(check_csrf), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Log out all devices of my account (e.g. lost phone)"""
    n = end_all_sessions(db, user.id)
    db.commit()
    request.session.clear()
    return JSONResponse({"ok": True, "ended": n}, headers={"Clear-Site-Data": '"cache"'})


@app.get("/api/auth/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "is_core": access.search_default(db, user),                 # Whether the user can search the whole default Immich (all-diaries view)
        "can_changelog": access.is_core_member(db, user),           # Groups that can see the change log
        "can_write": bool(access.writable_diary_ids(db, user)),      # Whether there is a diary where new entries can be written
        "must_change_password": bool(user.must_change_password),     # First login: the password must be changed before other features can be used
        "immich_on": settings_store.immich_on(),                     # Whether Immich is connected (Immich features are hidden when off)
        "idle_limit": int(security.ADMIN_IDLE.total_seconds()) if user.role == "admin" else None,   # Admin auto-logout (s)
    }


# ---------- Diary selection · change log ----------

# ---------- My diaries (created and managed by the owner) ----------

LABEL_KEY_RE = re.compile(r"^[^,#%&|]{1,12}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_LABELS = 12


class OwnerLinkIn(BaseModel):
    group_id: int
    can_edit: bool = False
    default_on: bool = True
    color: str = ""          # Audience icon color (#rrggbb or empty)
    search_off: bool | None = None   # Owner turns off the admin-allowed 'photo search' (None = unchanged)
    loc_off: bool | None = None      # Owner turns off the admin-allowed 'location'
    people_off: bool | None = None   # Owner turns off the admin-allowed 'people'


MAX_CHIPS = 12


class ChipIn(BaseModel):
    key: str | None = Field(default=None, max_length=30)    # Key of an existing chip; empty for a new chip
    name: str = Field(min_length=1, max_length=20)
    unit: str = Field(default="", max_length=12)


def _set_measurements(db: Session, entry: DiaryEntry, values: dict) -> None:
    """Save chip values: only chips of that diary are accepted. A null value deletes that chip record."""
    chips = {c.key: c for c in db.scalars(select(DiaryChip).where(DiaryChip.diary_id == entry.diary_id)).all()}
    cur = {mm.metric: mm for mm in db.scalars(select(Measurement).where(Measurement.entry_id == entry.id)).all()}
    for key, val in values.items():
        if key not in chips and key not in cur:
            raise HTTPException(status_code=400, detail="이 일기장에 없는 칩입니다.")
        if val is None:
            if key in cur:
                db.delete(cur[key])
            continue
        if val != val or abs(val) > 1e9:          # NaN or too large
            raise HTTPException(status_code=400, detail="칩 값이 올바르지 않습니다.")
        unit = chips[key].unit if key in chips else cur[key].unit
        if key in cur:
            cur[key].value, cur[key].unit = float(val), unit
        else:
            db.add(Measurement(entry_id=entry.id, metric=key, value=float(val), unit=unit))


_CHIP_NAMES = {"height": ("키", 0), "weight": ("몸무게", 1), "head": ("머리둘레", 2)}


def _ensure_chip(db: Session, diary_id: int, key: str, unit: str) -> None:
    """Imported height/weight etc.: create the chip in the diary if missing (leave it if it is in the trash)"""
    if db.scalar(select(DiaryChip.id).where(DiaryChip.diary_id == diary_id, DiaryChip.key == key)):
        return
    for o in db.new:
        if isinstance(o, DiaryChip) and o.diary_id == diary_id and o.key == key:
            return
    name, sort = _CHIP_NAMES.get(key, (key, 9))
    db.add(DiaryChip(diary_id=diary_id, key=key, name=name, unit=unit or "", sort=sort))


def _chips_of(db: Session, diary_id: int) -> list[dict]:
    return [{"key": c.key, "name": c.name, "unit": c.unit, "trashed": bool(c.trashed)}
            for c in db.scalars(select(DiaryChip).where(DiaryChip.diary_id == diary_id).order_by(DiaryChip.trashed, DiaryChip.sort, DiaryChip.id)).all()]


class LabelIn(BaseModel):
    key: str = Field(max_length=20)
    color: str = Field(default="#888888", max_length=9)


class MyDiaryCreate(BaseModel):
    name: str = Field(max_length=80)
    from_diary_id: int | None = None        # Copy groups, labels, calendars and settings from this diary as initial values (empty: my first diary)


class MyDiaryUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    title: str | None = Field(default=None, max_length=80)       # Header main title
    subtitle: str | None = Field(default=None, max_length=40)    # Header subtitle
    links: list[OwnerLinkIn] | None = Field(default=None, max_length=50)
    labels: list[LabelIn] | None = Field(default=None, max_length=MAX_LABELS)
    chips: list[ChipIn] | None = Field(default=None, max_length=MAX_CHIPS)
    calendar_ids: str | None = Field(default=None, max_length=500)
    dday_base: date | None = None
    clear_dday: bool = False                 # true to hide the D+ display
    photos_on: bool | None = None
    tag_sync: bool | None = None
    default_person: str | None = Field(default=None, max_length=80)   # Empty: no default person (all photos)
    gcal_mode: str | None = None             # How Google events are imported: prefix · anywhere · all
    priv_loc: str | None = None              # Location visibility (within the admin limit): exact · mid · coarse · hide · '' (use the limit)
    priv_people: str | None = None           # People visibility (within the admin limit): show · hide · ''


def _visible_diary_ids(db: Session, user: User) -> set[int]:
    """Diaries whose name/labels are shown in the UI: owner / linked group / contains visible entries"""
    if user.role == "admin":
        return set()
    ids = set(db.scalars(access._owned_diary_ids(user)).all())
    ids |= set(db.scalars(access._my_diary_ids(user)).all())
    ids |= {d for d in db.scalars(select(DiaryEntry.diary_id).where(access.can_see_cond(user)).distinct()).all() if d is not None}
    return ids


PHOTO_SOURCES = ("immich", access.OWN_IMMICH, "gdrive", "none")


def _photo_src(d: Diary | None) -> str:
    """Diary photo source: immich (default Immich) · immich_own (this diary's own Immich) · gdrive · none (text only)."""
    src = (d.photo_source if d is not None else "") or "immich"
    return src if src in PHOTO_SOURCES else "immich"


def _default_photo_src(db: Session, user: User | None) -> str:
    """Default photo source for a new diary: Immich if Immich is on and the person can see those photos (core family), otherwise none."""
    if settings_store.immich_on() and (user is None or access.search_default(db, user)):
        return "immich"
    return "none"


def _diary_out(db: Session, d: Diary, user: User, writable: set[int], gnames: dict[int, str], unames: dict[int, str]) -> dict:
    is_owner = d.owner_id == user.id
    out = {
        "id": d.id, "name": d.name,
        "title": d.title or d.name, "subtitle": d.subtitle or "",
        "owner_id": d.owner_id, "owner_name": unames.get(d.owner_id) if d.owner_id else None,
        "is_owner": is_owner, "can_write": d.id in writable,
        "labels": [{"key": l.key, "color": l.color} for l in db.scalars(
            select(DiaryLabel).where(DiaryLabel.diary_id == d.id, DiaryLabel.trashed.is_(False)).order_by(DiaryLabel.sort, DiaryLabel.id)).all()],
        "labels_trash": [{"key": l.key, "color": l.color} for l in db.scalars(
            select(DiaryLabel).where(DiaryLabel.diary_id == d.id, DiaryLabel.trashed.is_(True)).order_by(DiaryLabel.id)).all()] if is_owner else [],
        "chips": _chips_of(db, d.id),      # Trashed ones are sent too: to show value names of existing entries
        "photos_on": bool(d.photos_on), "tag_sync": bool(d.tag_sync),
        "default_person": d.default_person or "",
        "dday_base": d.dday_base.isoformat() if d.dday_base else None,
    }
    if is_owner or d.id in writable:          # Drawing audience chips needs the linked groups (writers only)
        cur = {r.group_id: r for r in db.scalars(select(DiaryGroup).where(DiaryGroup.diary_id == d.id)).all()}
        out["links"] = [
            {"group_id": r.group_id, "name": gnames.get(r.group_id, "?"), "can_edit": bool(r.can_edit), "default_on": bool(r.default_on),
             "color": r.color or "",
             # Photo permissions: admin-allowed (photo_search · photo_loc · photo_people) and owner-disabled (…_off)
             "photo_search": bool(r.photo_search), "photo_loc": bool(r.photo_loc), "photo_people": bool(r.photo_people),
             "search_off": bool(r.search_off), "loc_off": bool(r.loc_off), "people_off": bool(r.people_off)}
            for r in sorted(cur.values(), key=lambda x: x.group_id)
        ]
        if is_owner:          # Admin-allowed groups: the owner can only remove view / co-write within these
            out["link_limits"] = [{"group_id": l.group_id, "name": gnames.get(l.group_id, "?"), "can_edit": bool(l.can_edit),
                                   "linked": l.group_id in cur}
                                  for l in db.scalars(select(DiaryGroupLimit).where(DiaryGroupLimit.diary_id == d.id).order_by(DiaryGroupLimit.group_id)).all()]
    if is_owner:                              # Audience: the admin limit and the owner's choice
        out["privacy"] = {"loc_max": d.priv_loc_max, "loc": d.priv_loc or "", "people_max": d.priv_people_max,
                          "people": d.priv_people or "", "owner_search": bool(d.owner_search),
                          "owner_loc": bool(d.owner_loc), "owner_people": bool(d.owner_people)}
    out["has_calendar"] = bool(gcal.parse_ids(d.calendar_ids)) and d.id in writable   # Only meaningful for writers
    out["gcal_mode"] = d.gcal_mode if d.gcal_mode in gcal.GCAL_MODES else "prefix"
    out["photo_source"] = _photo_src(d)
    # Whether Immich features can be used in this diary / whether this person can search Immich in this diary's context
    out["immich_on"] = immich_scope.on_for(db, d.id)
    out["photo_search"] = access.can_photo_search(db, user, d.id)
    if is_owner:      # Even owners see only the last few characters instead of the full ID (so folder IDs do not leak via screen/screenshots; only admins can change it)
        fid = gdrive.parse_folder(d.drive_folder)
        out["drive_hint"] = ("…" + fid[-3:]) if fid else ""
    if is_owner:
        out["calendar_hints"] = [_mask_cal(c) for c in gcal.parse_ids(d.calendar_ids)]
    return out


@app.get("/api/my/diaries")
def my_diaries(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Diaries I can see and their settings. The first writable_ids entry is the default diary for new entries."""
    writable = access.writable_diary_ids(db, user)
    ids = _visible_diary_ids(db, user) | set(writable)
    gnames = dict(db.execute(select(FamilyGroup.id, FamilyGroup.name)).all())
    unames = dict(db.execute(select(User.id, User.display_name)).all())
    diaries = db.scalars(select(Diary).where(Diary.id.in_(ids)).order_by(Diary.id)).all() if ids else []
    out = {"items": [_diary_out(db, d, user, set(writable), gnames, unames) for d in diaries], "writable_ids": writable}
    if user.role == "editor":                 # List used when choosing groups to link to a diary (group membership is managed by the admin)
        out["groups"] = [{"id": g, "name": n} for g, n in sorted(gnames.items())]
        out["sa_email"] = gcal.service_account_email()   # Address to share calendars with (shown in the diary settings help)
    return _json_cached(request, out)


def _owned_diary(db: Session, user: User, diary_id: int) -> Diary:
    d = db.get(Diary, diary_id)
    if not d or d.owner_id != user.id or user.role != "editor":
        raise HTTPException(status_code=404, detail="내가 관리하는 일기장이 아닙니다.")
    return d


def _copy_diary_settings(db: Session, src: Diary | None, dst: Diary, include_links: bool = True) -> None:
    """Initial values of a new diary: the source diary's group links, labels, calendars and settings (only the 4 default labels if no source)"""
    if src is None:
        for i, (k, c) in enumerate(access.DEFAULT_LABELS):
            db.add(DiaryLabel(diary_id=dst.id, key=k, color=c, sort=i))
        dst.calendar_ids = ""                    # Calendars are linked per diary by the admin
        dst.gcal_mode = "anywhere"               # New diaries: label anywhere in the title (so calendars not organized by labels are still matched)
        dst.default_person = ""
        return
    dst.calendar_ids, dst.dday_base, dst.photos_on, dst.tag_sync = src.calendar_ids, src.dday_base, src.photos_on, src.tag_sync
    dst.default_person = src.default_person or ""
    dst.gcal_mode = src.gcal_mode or "prefix"
    for l in db.scalars(select(DiaryLabel).where(DiaryLabel.diary_id == src.id, DiaryLabel.trashed.is_(False))).all():
        db.add(DiaryLabel(diary_id=dst.id, key=l.key, color=l.color, sort=l.sort))
    # Keep the audience limit (never wider than what the admin set). The owner's choice too.
    dst.priv_loc_max, dst.priv_loc = src.priv_loc_max, src.priv_loc or ""
    dst.priv_people_max, dst.priv_people = src.priv_people_max, src.priv_people or ""
    same_lib = _photo_src(src) == "immich"      # Photo search permission is copied only between default-Immich diaries (same library)
    if src.owner_id is not None and src.owner_id == dst.owner_id:   # Only when copying my own diary (do not take over someone else's permissions)
        dst.owner_search = bool(src.owner_search) and same_lib
        dst.owner_loc, dst.owner_people = bool(src.owner_loc), bool(src.owner_people)
    if include_links:
        for r in db.scalars(select(DiaryGroup).where(DiaryGroup.diary_id == src.id)).all():
            db.add(DiaryGroupLimit(diary_id=dst.id, group_id=r.group_id, can_edit=r.can_edit, photo_search=r.photo_search,
                                   photo_loc=r.photo_loc, photo_people=r.photo_people))
            db.add(DiaryGroup(diary_id=dst.id, group_id=r.group_id, can_edit=r.can_edit, default_on=r.default_on, color=r.color or "",
                              photo_search=bool(r.photo_search) and same_lib,
                              photo_loc=bool(r.photo_loc), photo_people=bool(r.photo_people),
                              search_off=bool(r.search_off), loc_off=bool(r.loc_off), people_off=bool(r.people_off)))


@app.post("/api/my/diaries")
def create_my_diary(payload: MyDiaryCreate, user: User = Depends(require_write), _=Depends(check_csrf), db: Session = Depends(get_db)):
    name = _clean_name(payload.name, "일기장", 80)
    if db.scalar(select(Diary).where(Diary.name == name)):
        raise HTTPException(status_code=400, detail="같은 이름의 일기장이 있습니다.")
    src = None
    src_id = payload.from_diary_id if payload.from_diary_id is not None else access.default_diary_id(db, user)
    if src_id is not None:
        if src_id not in access.writable_diary_ids(db, user):      # Only diaries I write in can be copied
            raise HTTPException(status_code=403, detail="이 일기장의 설정은 가져올 수 없습니다.")
        src = db.get(Diary, src_id)
    d = Diary(name=name, owner_id=user.id, title=name, subtitle="", photo_source=_default_photo_src(db, user))
    db.add(d)
    db.flush()
    _copy_diary_settings(db, src, d)
    if src is not None and src.owner_id == user.id:
        if _photo_src(src) != access.OWN_IMMICH:     # Own Immich is linked per diary by the admin (keys are not copied)
            d.photo_source, d.drive_folder = _photo_src(src), src.drive_folder or ""   # For my own diary, the photo source is copied too
    if src is not None and src.owner_id != user.id:
        d.calendar_ids = ""                      # Do not copy calendars of diaries owned by others
    access.log_admin(db, user.username, "일기장 만들기(주인)", name + (f" — '{src.name}' 설정을 가져옴" if src else ""))
    db.commit()
    return {"id": d.id}


class LabelKeyIn(BaseModel):
    key: str = Field(min_length=1, max_length=20)


@app.post("/api/my/diaries/{diary_id}/labels/restore")
def restore_my_label(diary_id: int, payload: LabelKeyIn, user: User = Depends(require_write),
                     _=Depends(check_csrf), db: Session = Depends(get_db)):
    """Restore a label from the trash (entries with that label show it again)"""
    d = _owned_diary(db, user, diary_id)
    l = db.scalar(select(DiaryLabel).where(DiaryLabel.diary_id == d.id, DiaryLabel.key == payload.key, DiaryLabel.trashed.is_(True)))
    if not l:
        raise HTTPException(status_code=404, detail="휴지통에 그 라벨이 없습니다.")
    n = db.scalar(select(func.count()).select_from(DiaryLabel).where(DiaryLabel.diary_id == d.id, DiaryLabel.trashed.is_(False))) or 0
    if n >= MAX_LABELS:
        raise HTTPException(status_code=400, detail=f"라벨은 {MAX_LABELS}개까지입니다. 다른 라벨을 지운 뒤 복원해 주세요.")
    l.trashed, l.sort = False, n
    access.log_admin(db, user.username, "라벨 복원(주인)", f"{d.name}: {l.key}")
    db.commit()
    return {"ok": True}


@app.post("/api/my/diaries/{diary_id}/labels/purge")
def purge_my_label(diary_id: int, payload: LabelKeyIn, user: User = Depends(require_write),
                   _=Depends(check_csrf), db: Session = Depends(get_db)):
    """Permanently delete a trashed label. It is also removed from this diary's entries."""
    d = _owned_diary(db, user, diary_id)
    l = db.scalar(select(DiaryLabel).where(DiaryLabel.diary_id == d.id, DiaryLabel.key == payload.key))
    if not l:
        raise HTTPException(status_code=404, detail="그 라벨이 없습니다.")
    for e in db.scalars(select(DiaryEntry).where(DiaryEntry.diary_id == d.id, DiaryEntry.categories.like(f"%{l.key}%"))).all():
        ks = [k for k in (e.categories or "").split(",") if k and k != l.key]
        e.categories = ",".join(ks)
    access.log_admin(db, user.username, "라벨 완전 삭제(주인)", f"{d.name}: {l.key}")
    db.delete(l)
    db.commit()
    return {"ok": True}


@app.put("/api/my/diaries/{diary_id}")
def update_my_diary(diary_id: int, payload: MyDiaryUpdate, user: User = Depends(require_write),
                    _=Depends(check_csrf), db: Session = Depends(get_db)):
    d = _owned_diary(db, user, diary_id)
    changes: list[str] = []
    gnames = dict(db.execute(select(FamilyGroup.id, FamilyGroup.name)).all())
    if payload.name is not None:
        name = _clean_name(payload.name, "일기장", 80)
        if name != d.name:
            if db.scalar(select(Diary).where(Diary.name == name, Diary.id != d.id)):
                raise HTTPException(status_code=400, detail="같은 이름의 일기장이 있습니다.")
            changes.append(f"이름 {d.name} → {name}")
            d.name = name
    for field, label in (("title", "머리 제목"), ("subtitle", "머리 작은 제목")):
        v = getattr(payload, field)
        if v is not None and v.strip() != (getattr(d, field) or ""):
            setattr(d, field, v.strip())
            changes.append(f"{label} '{v.strip()}'")
    if payload.links is not None:
        new = {l.group_id: (bool(l.can_edit), bool(l.default_on)) for l in payload.links}
        if set(new) - set(gnames):
            raise HTTPException(status_code=400, detail="없는 그룹이 들어 있습니다.")
        colors = {}
        for l in payload.links:
            c = (l.color or "").strip()
            if c and not COLOR_RE.match(c):
                raise HTTPException(status_code=400, detail="그룹 색이 올바르지 않습니다.")
            colors[l.group_id] = c.lower()
        old_rows = {r.group_id: r for r in db.scalars(select(DiaryGroup).where(DiaryGroup.diary_id == d.id)).all()}
        limits = {l.group_id: l for l in db.scalars(select(DiaryGroupLimit).where(DiaryGroupLimit.diary_id == d.id)).all()}
        for gid, (ce, _do) in new.items():      # Only within the admin-allowed scope (no adding or widening)
            lim = limits.get(gid)
            if lim is None:
                raise HTTPException(status_code=403, detail=f"'{gnames.get(gid)}' 그룹은 관리자가 이 일기장에 허용하지 않았습니다.")
            if ce and not lim.can_edit:
                raise HTTPException(status_code=403, detail=f"'{gnames.get(gid)}' 그룹의 함께 쓰기는 관리자가 허용하지 않았습니다.")
        for gid, r in old_rows.items():
            if gid not in new:
                db.delete(r)
                changes.append(f"{gnames.get(gid)} 빼기")
            else:
                if (bool(r.can_edit), bool(r.default_on)) != new[gid]:
                    r.can_edit, r.default_on = new[gid]
                    changes.append(f"{gnames.get(gid)} → {'함께 쓰기' if r.can_edit else '보기'}{'' if r.default_on or r.can_edit else '(기본 꺼짐)'}")
                if (r.color or "") != colors[gid]:
                    r.color = colors[gid]
                    changes.append(f"{gnames.get(gid)} 색 {colors[gid] or '기본'}")
                lin = next(l for l in payload.links if l.group_id == gid)
                # Photo permissions: the owner can only toggle what the admin allowed (changing anything else has no effect)
                if lin.search_off is not None and r.photo_search and bool(r.search_off) != lin.search_off:
                    r.search_off = lin.search_off
                    changes.append(f"{gnames.get(gid)} 사진 검색 {'끔' if lin.search_off else '켬'}")
                for attr, allow, label in (("loc_off", "photo_loc", "위치"), ("people_off", "photo_people", "인물")):
                    v = getattr(lin, attr)
                    if v is not None and getattr(r, allow) and bool(getattr(r, attr)) != v:
                        setattr(r, attr, v)
                        changes.append(f"{gnames.get(gid)} {label} {'끔' if v else '켬'}")
        for gid, (ce, do) in new.items():
            if gid not in old_rows:
                lim = limits[gid]                # When restoring, use the admin-allowed photo permissions as they are
                db.add(DiaryGroup(diary_id=d.id, group_id=gid, can_edit=ce, default_on=do, color=colors[gid],
                                  photo_search=lim.photo_search, photo_loc=lim.photo_loc, photo_people=lim.photo_people))
                changes.append(f"{gnames.get(gid)} 추가({'함께 쓰기' if ce else '보기'})")
    for field, levels, mxf, label in (("priv_loc", access.PRIV_LOC, "priv_loc_max", "위치 공개"),
                                      ("priv_people", access.PRIV_PEOPLE, "priv_people_max", "인물 공개")):
        v = getattr(payload, field)
        if v is None:
            continue
        v = v.strip()
        if v and v not in levels:
            raise HTTPException(status_code=400, detail=f"{label} 값이 올바르지 않습니다.")
        mx = getattr(d, mxf) if getattr(d, mxf) in levels else levels[0]
        if v and levels.index(v) > levels.index(mx):
            raise HTTPException(status_code=403, detail=f"{label}는 관리자가 정한 범위보다 넓게 열 수 없어요.")
        if v != (getattr(d, field) or ""):
            setattr(d, field, v)
            changes.append(f"{label} {v or '관리자 한도대로'}")
    if payload.labels is not None:
        seen, cleaned = set(), []
        for l in payload.labels:
            key = l.key.strip()
            if not LABEL_KEY_RE.match(key):
                raise HTTPException(status_code=400, detail="라벨 이름은 1~12자로, 쉼표·#·%·&·| 없이 적어 주세요.")
            if key.lower() in seen:
                raise HTTPException(status_code=400, detail=f"라벨 '{key}' 이(가) 두 번 들어 있습니다.")
            if not COLOR_RE.match(l.color):
                raise HTTPException(status_code=400, detail="라벨 색이 올바르지 않습니다.")
            seen.add(key.lower())
            cleaned.append((key, l.color.lower()))
        rows = db.scalars(select(DiaryLabel).where(DiaryLabel.diary_id == d.id).order_by(DiaryLabel.sort, DiaryLabel.id)).all()
        byk = {l.key: l for l in rows}
        old = [(l.key, l.color) for l in rows if not l.trashed]
        if old != cleaned:
            keep = {k for k, _ in cleaned}
            for l in rows:                                   # Labels missing from the list are not deleted but moved to the trash
                if not l.trashed and l.key not in keep:
                    l.trashed = True
            for i, (k, c) in enumerate(cleaned):
                l = byk.get(k)
                if l is None:
                    db.add(DiaryLabel(diary_id=d.id, key=k, color=c, sort=i))
                else:                                        # If a trashed label has the same name, restore it as is
                    l.color, l.sort, l.trashed = c, i, False
            changes.append("라벨 " + (", ".join(k for k, _ in cleaned) or "없음"))
    if payload.chips is not None:
        rows = {c.key: c for c in db.scalars(select(DiaryChip).where(DiaryChip.diary_id == d.id)).all()}
        seen, keep = set(), set()
        for i, ci in enumerate(payload.chips):
            name, unit = ci.name.strip(), ci.unit.strip()
            if not name or any(ch in name for ch in ",#%&|"):
                raise HTTPException(status_code=400, detail="칩 이름은 1~20자로, 쉼표·#·%·&·| 없이 적어 주세요.")
            if name.lower() in seen:
                raise HTTPException(status_code=400, detail=f"칩 '{name}' 이(가) 두 번 들어 있습니다.")
            seen.add(name.lower())
            c = rows.get(ci.key) if ci.key else None
            if c is None:          # New chip (revive a trashed one with the same name)
                c = next((x for x in rows.values() if x.trashed and x.name.lower() == name.lower()), None)
            if c is None:
                c = DiaryChip(diary_id=d.id, key="c" + secrets.token_hex(4), name=name, unit=unit, sort=i)
                db.add(c)
                rows[c.key] = c
            c.name, c.unit, c.sort, c.trashed = name, unit, i, False
            keep.add(c.key)
        for c in rows.values():                 # Chips missing from the list: not deleted but trashed (values written in entries stay visible)
            if c.key not in keep:
                c.trashed = True
        changes.append("칩 " + (", ".join(c.name for c in payload.chips) or "없음"))
    if payload.calendar_ids is not None and payload.calendar_ids.strip() != (d.calendar_ids or ""):
        # The service account can read every calendar shared with it, so entering someone else's calendar ID would expose their events.
        # Therefore only the admin links calendars (Admin → Diaries).
        raise HTTPException(status_code=403, detail="구글 캘린더 연결은 관리자만 바꿀 수 있어요.")
    if payload.gcal_mode is not None and payload.gcal_mode != (d.gcal_mode or "prefix"):
        if payload.gcal_mode not in gcal.GCAL_MODES:
            raise HTTPException(status_code=400, detail="구글 일정 가져오기 방식이 올바르지 않습니다.")
        d.gcal_mode = payload.gcal_mode
        changes.append({"prefix": "구글 일정: 라벨로 시작", "anywhere": "구글 일정: 제목에 라벨", "all": "구글 일정: 모두"}[payload.gcal_mode])
    if payload.clear_dday and d.dday_base is not None:
        d.dday_base = None
        changes.append("D+ 끄기")
    elif payload.dday_base is not None and payload.dday_base != d.dday_base:
        d.dday_base = payload.dday_base
        changes.append(f"D+ 기준일 {payload.dday_base.isoformat()}")
    if payload.default_person is not None and payload.default_person.strip() != (d.default_person or ""):
        d.default_person = payload.default_person.strip()
        changes.append(f"기본 인물 '{d.default_person or '없음'}'")
    for field, label in (("photos_on", "사진 붙이기"), ("tag_sync", "Immich 태그 반영")):
        v = getattr(payload, field)
        if v is not None and bool(v) != bool(getattr(d, field)):
            setattr(d, field, bool(v))
            changes.append(f"{label} {'켬' if v else '끔'}")
    if changes:
        access.log_admin(db, user.username, "일기장 설정(주인)", f"{d.name}: " + "; ".join(changes))
        db.commit()
    return {"ok": True, "changed": bool(changes)}


@app.delete("/api/my/diaries/{diary_id}")
def delete_my_diary(diary_id: int, user: User = Depends(require_write), _=Depends(check_csrf), db: Session = Depends(get_db)):
    d = _owned_diary(db, user, diary_id)
    if db.scalar(select(func.count()).select_from(DiaryEntry).where(DiaryEntry.diary_id == d.id)):
        raise HTTPException(status_code=400, detail="일기가 들어 있는 일기장은 지울 수 없습니다.")
    db.execute(delete(DiaryGroup).where(DiaryGroup.diary_id == d.id))
    db.execute(delete(DiaryLabel).where(DiaryLabel.diary_id == d.id))
    db.execute(delete(DriveMedia).where(DriveMedia.diary_id == d.id))     # The Drive list too (so nothing is left over when the ID is reused)
    db.execute(delete(DriveSync).where(DriveSync.diary_id == d.id))
    access.log_admin(db, user.username, "일기장 지우기(주인)", d.name)
    immich_scope.save_keys(db, d.id, None, None)          # Own-Immich URL/key too (so nothing is left over when the ID is reused)
    db.delete(d)
    db.commit()
    return {"ok": True}


@app.get("/api/changelog")
def changelog(limit: int = Query(100, ge=1, le=500), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Record of admin changes to accounts, groups and diaries. Visible to the admin and core family."""
    if user.role != "admin" and not access.is_core_member(db, user):
        raise HTTPException(status_code=403, detail="변경 기록을 볼 수 있는 권한이 없습니다.")
    rows = db.scalars(select(AdminLog).order_by(AdminLog.id.desc()).limit(limit)).all()
    return {"items": [
        {"at": r.at.isoformat() + "Z", "admin_name": r.admin_name, "action": r.action, "detail": r.detail}
        for r in rows
    ]}


# ---------- Admin: accounts · groups · diaries ----------
# The admin works only in these screens and cannot see entry contents. Every change is recorded in the change log.

MIN_PASSWORD = 8
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,60}$")
MANAGED_ROLES = ("editor", "viewer")     # Roles selectable in the UI (admin accounts are created by tools only)


class AdminUserCreate(BaseModel):
    username: str = Field(max_length=60)
    display_name: str = Field(max_length=80)
    password: str = Field(max_length=MAX_PASSWORD_LEN)
    role: str = Field(default="viewer", max_length=20)


class AdminUserUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=80)
    role: str | None = Field(default=None, max_length=20)
    is_active: bool | None = None
    can_changelog: bool | None = None
    password: str | None = Field(default=None, max_length=MAX_PASSWORD_LEN)


class AdminGroupCreate(BaseModel):
    name: str
    is_core: bool = False
    photo_info: bool = False
    member_ids: list[int] = Field(default=[], max_length=500)


class AdminGroupUpdate(BaseModel):
    name: str | None = None
    is_core: bool | None = None
    photo_info: bool | None = None
    member_ids: list[int] | None = None


class DiaryLinkIn(BaseModel):
    group_id: int
    can_edit: bool = False
    photo_search: bool = False        # Allow photo search in this diary (admin only)
    photo_loc: bool = False           # Allow exact location in this diary (admin only)
    photo_people: bool = False        # Allow people in this diary (admin only)


class AdminDiaryCreate(BaseModel):
    name: str
    links: list[DiaryLinkIn] = []
    owner_id: int | None = None


class AdminDiaryUpdate(BaseModel):
    name: str | None = None
    links: list[DiaryLinkIn] | None = None
    owner_id: int | None = None          # 0 means no owner
    calendar_ids: str | None = Field(default=None, max_length=1000)   # Google Calendar IDs to link to this diary (comma separated)
    photo_source: str | None = None       # immich · gdrive
    drive_folder: str | None = Field(default=None, max_length=500)    # Google Drive folder link or ID
    owner_search: bool | None = None      # Owner photo search too
    owner_loc: bool | None = None         # Owner exact location too
    owner_people: bool | None = None      # Owner people too
    priv_loc_max: str | None = None       # Location visibility limit: exact · mid · coarse · hide
    priv_people_max: str | None = None    # People visibility limit: show · hide


def _clean_name(value: str, what: str, limit: int) -> str:
    name = (value or "").strip()
    if not name or len(name) > limit:
        raise HTTPException(status_code=400, detail=f"{what} 이름은 1~{limit}자로 입력해 주세요.")
    return name


@app.get("/api/admin/overview")
def admin_overview(admin: User = Depends(access.require_admin), db: Session = Depends(get_db)):
    members: dict[int, list[int]] = {}
    for gid, uid in db.execute(select(GroupMember.group_id, GroupMember.user_id)).all():
        members.setdefault(gid, []).append(uid)
    counts = dict(db.execute(select(DiaryEntry.diary_id, func.count()).group_by(DiaryEntry.diary_id)).all())
    links: dict[int, list[dict]] = {}
    eff = {(r.diary_id, r.group_id): r for r in db.scalars(select(DiaryGroup)).all()}
    for l in db.scalars(select(DiaryGroupLimit).order_by(DiaryGroupLimit.diary_id, DiaryGroupLimit.group_id)).all():
        r = eff.get((l.diary_id, l.group_id))
        links.setdefault(l.diary_id, []).append({
            "group_id": l.group_id, "can_edit": bool(l.can_edit), "photo_search": bool(l.photo_search),
            "photo_loc": bool(l.photo_loc), "photo_people": bool(l.photo_people),
            "search_off": bool(r and r.search_off), "loc_off": bool(r and r.loc_off), "people_off": bool(r and r.people_off),
            # What the owner reduced: removed view / lowered co-write to view
            "view_off": r is None, "write_off": bool(r is not None and l.can_edit and not r.can_edit)})
    # Google Drive photos still attached to entries of each diary (to offer moving them to Immich after a source change)
    drive_photos = dict(db.execute(select(DiaryEntry.diary_id, func.count(func.distinct(EntryPhoto.immich_asset_id)))
                                   .join(EntryPhoto, EntryPhoto.entry_id == DiaryEntry.id)
                                   .where(EntryPhoto.immich_asset_id.like(gdrive.PREFIX + "%"))
                                   .group_by(DiaryEntry.diary_id)).all())
    return {
        "me": admin.id,
        "users": [
            {"id": u.id, "username": u.username, "display_name": u.display_name, "role": u.role, "is_active": bool(u.is_active),
             "can_changelog": bool(u.can_changelog), "sessions": count_sessions(db, u.id)}
            for u in db.scalars(select(User).order_by(User.id)).all()
        ],
        "groups": [
            {"id": g.id, "name": g.name, "is_core": bool(g.is_core), "photo_info": bool(g.photo_info), "member_ids": sorted(members.get(g.id, []))}
            for g in db.scalars(select(FamilyGroup).order_by(FamilyGroup.id)).all()
        ],
        "diaries": [
            {"id": d.id, "name": d.name, "entry_count": counts.get(d.id, 0), "links": links.get(d.id, []), "owner_id": d.owner_id,
             "calendar_ids": ", ".join(gcal.parse_ids(d.calendar_ids)),
             "photo_source": _photo_src(d),
             "drive_folder": gdrive.parse_folder(d.drive_folder),
             "drive_sync": _drive_sync_out(db, d.id),
             "own_immich": _own_immich_out(d.id),
             "drive_photos": drive_photos.get(d.id, 0),
             "owner_search": bool(d.owner_search), "owner_loc": bool(d.owner_loc), "owner_people": bool(d.owner_people),
             "priv_loc_max": d.priv_loc_max, "priv_people_max": d.priv_people_max,
             "privacy": access.diary_privacy(db, d.id)}
            for d in db.scalars(select(Diary).order_by(Diary.id)).all()
        ],
        "sa_email": gcal.service_account_email(),
    }


def _own_immich_out(diary_id: int) -> dict:
    c = immich_scope.diary_conf(diary_id)
    return {"url": c["url"], "key_hint": _key_hint(c["key"]), "enabled": c["enabled"]}


def _mask_cal(cid: str) -> str:
    """Show calendar IDs shortened like '…44c@calendar.google'"""
    local, _, domain = cid.partition("@")
    short = "calendar.google" if "calendar.google" in domain else domain
    return f"…{local[-3:]}@{short}"


def _drive_sync_out(db: Session, diary_id: int) -> dict | None:
    st = db.get(DriveSync, diary_id)
    if st is None:
        return None
    return {"count": st.count, "error": st.error, "synced_at": st.synced_at.isoformat() + "Z" if st.synced_at else None}


class AppImportInput(BaseModel):
    source: str = "babytime"                    # babytime · kidsnote (backup folders uploaded to the Drive folder)
    folder: str = Field(default="", max_length=500)   # Export folder link to import (must be inside the Drive folder linked to the diary)
    dry_run: bool = True                        # If True, change nothing and only count what would be imported
    overwrite: bool = False                     # Replace with the imported text even on days that already have text
    password: str = Field(default="", max_length=MAX_PASSWORD_LEN)


def _apply_app_import(db: Session, d: Diary, user: User, entries: list[dict], dry: bool, overwrite: bool) -> dict:
    """Put imported per-date entries into the diary (shared by Drive import and TXT upload).
    For each date, create the entry if missing, fill the text if empty (or overwrite), and attach height/weight and (if any) Drive photos."""
    rep = {"found": len(entries), "new": 0, "text_filled": 0, "text_kept": 0, "photos": 0, "photos_missing": 0,
           "measures": 0, "videos_skipped": 0, "max_video_seconds": drive_index.MAX_VIDEO_SECONDS, "first": entries[0]["date"].isoformat() if entries else None,
           "last": entries[-1]["date"].isoformat() if entries else None, "dry_run": dry}
    if not entries:
        return rep
    existing: dict[date, DiaryEntry] = {}
    for e in db.scalars(select(DiaryEntry).where(DiaryEntry.diary_id == d.id).order_by(DiaryEntry.id)).all():
        existing.setdefault(e.entry_date, e)
    for item in entries:
        ent = existing.get(item["date"])
        text = item["content"]
        if ent is None:
            rep["new"] += 1
            if not dry:
                ent = DiaryEntry(entry_date=item["date"], title=None, text=text, kind="diary", audience="diary",
                                 d_day=item["day"], created_by=user.id, diary_id=d.id, source_file="babytime")
                db.add(ent)
                db.flush()
                existing[item["date"]] = ent
        elif overwrite or not (ent.text or "").strip():
            rep["text_filled"] += 1
            if not dry and text:
                ent.text = text
                if ent.d_day is None:
                    ent.d_day = item["day"]
        else:
            rep["text_kept"] += 1
        rep["photos_missing"] += len(item["missing"])
        have = set()
        if ent is not None and ent.id:
            have = {a for (a,) in db.execute(select(EntryPhoto.immich_asset_id).where(EntryPhoto.entry_id == ent.id)).all()}
        order = len(have)
        if not dry:
            # Set the 'capture date' of photos attached to this entry to the entry date (photos without capture info that were dated by upload)
            for k, f in enumerate(item["files"]):
                t = datetime(item["date"].year, item["date"].month, item["date"].day, 12, 0, 0) + timedelta(seconds=k)
                for m in db.scalars(select(DriveMedia).where(DriveMedia.file_id == f["id"])).all():
                    if (f.get("imageMediaMetadata") or {}).get("time"):
                        continue                       # Capture info inside the photo is more accurate when present
                    m.taken_at, m.taken_day = t, t.date()
        for f in item["files"]:
            aid = gdrive.PREFIX + f["id"]
            if aid in have or not gdrive.ASSET_RE.match(aid):
                continue
            frow = gdrive.media_row(f)
            if frow["is_video"] and not drive_index.video_ok(frow["duration"]):
                rep["videos_skipped"] += 1           # Drive videos travel as originals, so only short ones
                continue
            rep["photos"] += 1
            if not dry:
                row = gdrive.media_row(f)
                db.add(EntryPhoto(entry_id=ent.id, immich_asset_id=aid, display_order=order,
                                  media_type="VIDEO" if row["is_video"] else "IMAGE", duration=row["duration"],
                                  checksum=row["sha1"] or row["md5"], file_name=row["name"] or None))
            have.add(aid)
            order += 1
        for m in item["measures"]:
            if ent is None or not ent.id:
                rep["measures"] += 1
                continue
            cur = db.scalar(select(Measurement).where(Measurement.entry_id == ent.id, Measurement.metric == m["metric"]))
            if cur is None:
                rep["measures"] += 1
                if not dry:
                    db.add(Measurement(entry_id=ent.id, metric=m["metric"], value=m["value"], unit=m["unit"]))
                    _ensure_chip(db, d.id, m["metric"], m["unit"])
    if not dry:
        access.log_admin(db, user.username, "베이비타임 일기 가져오기",
                         f"{d.name} · {rep['first']}~{rep['last']} · 새 일기 {rep['new']} · 글 채움 {rep['text_filled']} · 사진 {rep['photos']}")
        db.commit()
    else:
        db.rollback()
    return rep


@app.post("/api/my/diaries/{diary_id}/import-app")
async def import_app_diary(diary_id: int, payload: AppImportInput, user: User = Depends(require_write),
                           _=Depends(check_csrf), db: Session = Depends(get_db)):
    """Import diaries exported by a parenting app into this diary.
    - BabyTime: create or fill an entry per date and attach text, height/weight and Drive photos.
    - Kidsnote: backup folders uploaded to the Drive folder, one entry per post (runs in the background; see .../import-app/status).
    - Only co-writers of the diary, and only diaries whose photo source is Google Drive.
    - The import folder must be inside the Drive folder linked by the admin (so others' folders cannot be pulled in).
    - Photos are matched by name only in the folder containing each export file and below."""
    d = db.get(Diary, diary_id)
    if d is None or diary_id not in access.writable_diary_ids(db, user):
        raise HTTPException(status_code=404, detail="일기장을 찾을 수 없습니다.")
    if d.photo_source != "gdrive" or not gdrive.parse_folder(d.drive_folder):
        raise HTTPException(status_code=400, detail="사진 출처가 구글 드라이브인 일기장에서만 가져올 수 있어요.")
    if payload.source not in ("babytime", "kidsnote"):
        raise HTTPException(status_code=400, detail="가져올 앱이 올바르지 않습니다.")
    root = gdrive.parse_folder(d.drive_folder)
    src = gdrive.parse_folder(payload.folder) or root
    db.commit()      # Do not hold the DB connection while scanning Google Drive (it reopens automatically when used again below)
    if not await gdrive.is_inside(src, root):
        raise HTTPException(status_code=400, detail="가져올 폴더는 이 일기장에 연결된 구글 드라이브 폴더 안에 있어야 해요.")
    if not payload.dry_run:
        bkey = f"imp:{user.id}"
        throttle_check(db, bkey)
        if not verify_password(payload.password, user.password_hash):
            throttle_record(db, [bkey])
            raise HTTPException(status_code=403, detail="비밀번호가 맞지 않습니다.")
        throttle_clear(db, bkey)

    db.commit()
    if payload.source == "kidsnote":
        if payload.dry_run:
            return await _kn_drive_preview(db, d, src)
        return _kn_drive_start(d, user, src)
    entries = await gdrive.babytime_exports(src)
    return _apply_app_import(db, d, user, entries, payload.dry_run, payload.overwrite)


# ---------- Kidsnote backup uploaded to a Google Drive diary's folder ----------
# Same folder layout as the NAS import ('2021-06-25-title-number/text.txt, photos/001.jpg, videos/001.mp4'):
# one folder = one entry for that day, label Edu, photos are the Drive files in that folder. Runs in the background
# (listing and reading hundreds of posts can take longer than a proxy waits); the UI polls the status.
_KN_DRIVE_JOBS: dict[int, dict] = {}


def _kn_drive_key(diary_id: int, item: dict) -> str:
    return f"kidsnote-gd:{diary_id}:{item['key']}"[:300]


def _kn_drive_counts(db: Session, d: Diary, items: list[dict]) -> dict:
    keys = [_kn_drive_key(d.id, it) for it in items]
    done = set()
    for i in range(0, len(keys), 500):
        done |= {k for (k,) in db.execute(select(DiaryEntry.import_key).where(DiaryEntry.import_key.in_(keys[i:i + 500]))).all()}
    todo = [it for it, k in zip(items, keys) if k not in done]
    photos = videos = long_videos = 0
    for it in todo:
        for f in it["files"]:
            row = gdrive.media_row(f)
            if not row["is_video"]:
                photos += 1
            elif drive_index.video_ok(row["duration"]):
                videos += 1
            else:
                long_videos += 1
    return {"found": len(items), "new": len(todo), "existing": len(items) - len(todo), "photos": photos, "videos": videos,
            "videos_skipped": long_videos, "max_video_seconds": drive_index.MAX_VIDEO_SECONDS,
            "first": items[0]["date"].isoformat() if items else None, "last": items[-1]["date"].isoformat() if items else None,
            "todo": todo}


async def _kn_drive_preview(db: Session, d: Diary, src: str) -> dict:
    items = await gdrive.kidsnote_posts(src)
    rep = _kn_drive_counts(db, d, items)
    rep.pop("todo")
    rep.update(source="kidsnote", dry_run=True)
    return rep


def _kn_drive_start(d: Diary, user: User, src: str) -> dict:
    st = _KN_DRIVE_JOBS.get(d.id)
    if st and st.get("running"):
        raise HTTPException(status_code=409, detail="이 일기장에서 키즈노트 가져오기가 이미 진행 중이에요.")
    st = {"running": True, "phase": "폴더 읽는 중", "done": 0, "total": 0, "result": None, "error": None, "user_id": user.id}
    _KN_DRIVE_JOBS[d.id] = st
    st["_task"] = asyncio.create_task(_kn_drive_job(d.id, user.id, user.username, src, st))   # Keep a reference
    return {"source": "kidsnote", "started": True}


async def _kn_drive_job(diary_id: int, user_id: int, username: str, src: str, st: dict) -> None:
    try:
        items = await gdrive.kidsnote_posts(src)
        with Session(engine) as db:
            d = db.get(Diary, diary_id)
            rep = _kn_drive_counts(db, d, items)
        todo = rep.pop("todo")
        st.update(phase="글 읽는 중", total=len(todo))
        texts = await gdrive.download_texts([it["text_id"] for it in todo if it.get("text_id")])
        st["phase"] = "일기 만드는 중"
        res = {"source": "kidsnote", "found": rep["found"], "existing": rep["existing"], "created": 0, "photos": 0,
               "videos_skipped": 0, "max_video_seconds": rep["max_video_seconds"], "failed": [], "label_missing": False,
               "first": rep["first"], "last": rep["last"]}
        with Session(engine) as db:
            # Label (Edu): create it in the diary if missing (or restore it from the trash)
            label = kidsnote.LABEL
            lab = db.scalar(select(DiaryLabel).where(DiaryLabel.diary_id == diary_id, DiaryLabel.key == label))
            if lab is None:
                n = db.scalar(select(func.count()).select_from(DiaryLabel).where(DiaryLabel.diary_id == diary_id, DiaryLabel.trashed.is_(False))) or 0
                if n < MAX_LABELS:
                    db.add(DiaryLabel(diary_id=diary_id, key=label, color="#6a5acd", sort=n))
                else:
                    label, res["label_missing"] = "", True
            elif lab.trashed:
                lab.trashed = False
            db.commit()
            for it in todo:
                try:
                    no = (db.scalar(select(func.max(DiaryEntry.entry_no_in_day)).where(
                        DiaryEntry.diary_id == diary_id, DiaryEntry.entry_date == it["date"])) or 0) + 1
                    e = DiaryEntry(diary_id=diary_id, entry_date=it["date"], entry_no_in_day=no, title=it["title"] or None,
                                   text=texts.get(it.get("text_id") or "", ""), kind="diary", created_by=user_id,
                                   categories=label, audience="diary", import_key=_kn_drive_key(diary_id, it),
                                   source_file=("kidsnote:" + it["key"])[-255:])
                    db.add(e)
                    db.flush()
                    order = 0
                    noon = datetime.combine(it["date"], datetime.min.time()).replace(hour=12)
                    for k, f in enumerate(it["files"]):
                        aid = gdrive.PREFIX + f["id"]
                        if not gdrive.ASSET_RE.match(aid):
                            continue
                        row = gdrive.media_row(f)
                        if row["is_video"] and not drive_index.video_ok(row["duration"]):
                            res["videos_skipped"] += 1        # Drive videos travel as originals, so only short ones
                            continue
                        db.add(EntryPhoto(entry_id=e.id, immich_asset_id=aid, display_order=order,
                                          media_type="VIDEO" if row["is_video"] else "IMAGE", duration=row["duration"],
                                          checksum=row["sha1"] or row["md5"], file_name=row["name"] or None))
                        order += 1
                        res["photos"] += 1
                        # Stored Drive list: files without capture info get the post date (until the next listing does the same)
                        if not (f.get("imageMediaMetadata") or {}).get("time"):
                            t = noon + timedelta(seconds=k)
                            for m in db.scalars(select(DriveMedia).where(DriveMedia.file_id == f["id"])).all():
                                m.taken_at, m.taken_day = t, t.date()
                    db.commit()
                    res["created"] += 1
                except Exception as exc:          # Skip only this post and continue (pressing again later resumes)
                    db.rollback()
                    log.warning("Kidsnote (Drive) import failed %s: %r", it["key"], exc)
                    res["failed"].append(f"{it['date']} {it['title']}")
                st["done"] += 1
            d = db.get(Diary, diary_id)
            access.log_admin(db, username, "키즈노트 가져오기 (구글 드라이브)",
                             f"{d.name if d else diary_id} · 일기 {res['created']}편 · 사진 {res['photos']}개 · 실패 {len(res['failed'])}")
            db.commit()
        st["result"] = res
    except Exception as exc:
        log.exception("Kidsnote (Drive) import error")
        st["error"] = exc.detail if isinstance(exc, HTTPException) else "가져오는 중 오류가 났어요."
    finally:
        st["running"] = False


@app.get("/api/my/diaries/{diary_id}/import-app/status")
def my_diary_import_status(diary_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Progress of the background Kidsnote (Drive) import of this diary (co-writers only)."""
    if diary_id not in access.writable_diary_ids(db, user):
        raise HTTPException(status_code=404, detail="일기장을 찾을 수 없습니다.")
    st = _KN_DRIVE_JOBS.get(diary_id)
    if not st:
        return {"running": False, "result": None}
    return {k: st[k] for k in ("running", "phase", "done", "total", "result", "error")}


_DRIVE_REFRESH_AT: dict[int, float] = {}


@app.post("/api/my/diaries/{diary_id}/drive-refresh")
async def my_drive_refresh(diary_id: int, user: User = Depends(get_current_user), _=Depends(check_csrf),
                           db: Session = Depends(get_db)):
    """↻ in the photo picker: re-fetch this diary's Drive folder list now (co-writers only, once per minute per diary)."""
    d = db.get(Diary, diary_id)
    if d is None or diary_id not in access.writable_diary_ids(db, user) or d.photo_source != "gdrive":
        raise HTTPException(status_code=404, detail="일기장을 찾을 수 없습니다.")
    now = time.time()
    if now - _DRIVE_REFRESH_AT.get(diary_id, 0) < 60:
        raise HTTPException(status_code=429, detail="방금 새로 받았어요. 1분 뒤에 다시 눌러 주세요.")
    _DRIVE_REFRESH_AT[diary_id] = now
    st = await drive_index.ensure_synced(db, d, force=True)
    return {"count": st.count}


@app.post("/api/admin/diaries/{diary_id}/drive-sync")
async def admin_drive_sync(diary_id: int, admin: User = Depends(access.require_admin), _=Depends(check_csrf),
                           db: Session = Depends(get_db)):
    """Re-fetch the Drive folder list now (for connection checks)."""
    d = db.get(Diary, diary_id)
    if not d:
        raise HTTPException(status_code=404, detail="일기장을 찾을 수 없습니다.")
    st = await drive_index.ensure_synced(db, d, force=True)
    days = db.execute(select(func.min(DriveMedia.taken_day), func.max(DriveMedia.taken_day))
                      .where(DriveMedia.diary_id == d.id)).first()
    return {"count": st.count, "first_day": days[0].isoformat() if days and days[0] else None,
            "last_day": days[1].isoformat() if days and days[1] else None}


# ---------- Admin → Connections: Immich · Google service account ----------
def _key_hint(k: str) -> str:
    return ("…" + k[-4:]) if k else ""


def _google_status() -> dict:
    email = gcal.service_account_email()
    return {"configured": bool(email), "email": email}


@app.get("/api/admin/connections")
def admin_connections(admin: User = Depends(access.require_admin)):
    c = settings_store.immich_conf()
    return {
        "immich": {"enabled": c["enabled"], "source": c["source"], "url": c["url"], "key_hint": _key_hint(c["key"]),
                   "blocked": c["source"] == "blocked",
                   "public_only": settings_store.immich_mode() == "public"},
        "google": _google_status(),
        "privacy": settings_store.privacy(),
        "vault": _vault_status(c["key"]),
    }


def _vault_status(immich_key: str) -> dict:
    """Key sealing status: on (FD_DATA_KEY set) · problem (sealed keys cannot be unsealed → must be re-entered)"""
    problem = []
    with Session(engine) as db:
        rows = db.scalars(select(AppSetting).where(or_(AppSetting.key == "immich_api_key", AppSetting.key.like("dimmich_key:%")))).all()
    for r in rows:
        if vault.is_sealed(r.value):
            try:
                vault.unseal(r.value)
            except vault.VaultError:
                problem.append("Immich API 키" if r.key == "immich_api_key" else "일기장 전용 Immich API 키")
    if os.path.isfile(gcal.SA_FILE):
        try:
            vault.read_file(gcal.SA_FILE)
        except (vault.VaultError, OSError):
            problem.append("구글 키 파일")
    sealed = sum(1 for r in rows if vault.is_sealed(r.value))
    return {"on": vault.enabled(), "sealed": sealed, "plain": sum(1 for r in rows if r.value and not vault.is_sealed(r.value)),
            "problem": list(dict.fromkeys(problem))}


class PrivacyIn(BaseModel):
    location: str = Field(pattern="^(exact|mid|coarse|hide)$")
    people: str = Field(pattern="^(show|hide)$")


@app.put("/api/admin/privacy")
def admin_set_privacy(payload: PrivacyIn, admin: User = Depends(access.require_admin), _=Depends(check_csrf),
                      db: Session = Depends(get_db)):
    """How much photo location/people to show to people outside the core family."""
    settings_store.set_many(db, {"privacy_location": payload.location, "privacy_people": payload.people})
    access.log_admin(db, admin.username, "사진 정보 공개 범위", f"위치 {payload.location} · 인물 {payload.people}")
    db.commit()
    return settings_store.privacy()


def _immich_allowed_or_403() -> None:
    if not settings_store.immich_allowed():
        raise HTTPException(status_code=403, detail="이 서버에서는 Immich 연결을 쓰지 않도록 되어 있어요 (도커 설정 IMMICH_ALLOWED=false).")


class ImmichConnIn(BaseModel):
    enabled: bool
    url: str = Field(default="", max_length=300)
    api_key: str = Field(default="", max_length=300)    # Empty: keep using the stored key


@app.put("/api/admin/connections/immich")
def admin_set_immich(payload: ImmichConnIn, admin: User = Depends(access.require_admin), _=Depends(check_csrf),
                     db: Session = Depends(get_db)):
    _immich_allowed_or_403()
    url = settings_store.clean_url(payload.url) if payload.url.strip() else ""
    if payload.url.strip() and not url:
        raise HTTPException(status_code=400, detail="Immich 주소가 올바르지 않아요. (예: http://192.168.0.10:2283)")
    if url and settings_store.immich_mode() == "public" and not url.startswith("https://"):
        raise HTTPException(status_code=400, detail="이 서버에서는 Immich 를 https 주소로만 연결할 수 있어요.")
    key = payload.api_key.strip() or settings_store.get("immich_api_key")
    if payload.enabled and not (url and key):
        raise HTTPException(status_code=400, detail="연결하려면 Immich 주소와 API 키가 모두 필요해요.")
    settings_store.set_many(db, {"immich_enabled": "1" if payload.enabled else "0", "immich_url": url or None,
                                 "immich_api_key": key or None})
    access.log_admin(db, admin.username, "Immich 연결", f"{'켜기' if payload.enabled else '끄기'} · {url or '주소 없음'}"
                     + (" · 키 바꿈" if payload.api_key.strip() else ""))
    db.commit()
    return {"ok": True}


@app.post("/api/admin/connections/immich/test")
async def admin_test_immich(payload: ImmichConnIn, admin: User = Depends(access.require_admin), _=Depends(check_csrf)):
    """Test the connection before saving (empty key: use the stored key)."""
    _immich_allowed_or_403()
    url = settings_store.clean_url(payload.url)
    key = payload.api_key.strip() or settings_store.get("immich_api_key")
    if payload.url.strip() and not url:
        raise HTTPException(status_code=400, detail="Immich 주소가 올바르지 않아요. (예: http://192.168.0.10:2283)")
    if not url or not key:
        raise HTTPException(status_code=400, detail="Immich 주소와 API 키를 넣어 주세요.")
    return await _test_immich(url, key)


async def _test_immich(url: str, key: str) -> dict:
    client = ImmichClient(url, key)
    # Test with what the app actually uses: photo search (checks key permissions). Version/user name are skipped without permission
    # (Immich API keys can be created with selected permissions, so a key without user.read is fine for the diary)
    try:
        await client.request("POST", "/search/metadata", json={"size": 1})
    except HTTPException as exc:
        hint = " API 키에 사진 읽기·검색 권한(asset.read, 또는 '모든 권한')이 있는지 확인해 주세요." if "403" in str(exc.detail) else ""
        msg = str(exc.detail).rstrip(".")
        raise HTTPException(status_code=502, detail=f"연결하지 못했어요: {msg}.{hint}")
    v, who = "", ""
    try:
        ver = (await client.request("GET", "/server/version")).json()
        v = f"{ver.get('major')}.{ver.get('minor')}.{ver.get('patch')}" if isinstance(ver, dict) else ""
    except HTTPException:
        pass
    try:
        me_ = (await client.request("GET", "/users/me")).json()
        who = (me_ or {}).get("name") or (me_ or {}).get("email") or ""
    except HTTPException:
        pass
    return {"ok": True, "version": v or "?", "user": who}


# ---------- Admin → Diaries: diary-specific Immich ----------
class DiaryImmichIn(BaseModel):
    url: str = Field(default="", max_length=300)
    api_key: str = Field(default="", max_length=300)    # Empty: keep using the stored key


def _diary_immich_input(diary_id: int, payload: DiaryImmichIn) -> tuple[str, str]:
    _immich_allowed_or_403()
    url = settings_store.clean_url(payload.url)
    if not url:
        raise HTTPException(status_code=400, detail="Immich 주소가 올바르지 않아요. (예: https://photos.example.com)")
    if settings_store.immich_mode() == "public" and not url.startswith("https://"):
        raise HTTPException(status_code=400, detail="이 서버에서는 Immich 를 https 주소로만 연결할 수 있어요.")
    key = payload.api_key.strip() or immich_scope.diary_conf(diary_id)["key"]
    if not key:
        raise HTTPException(status_code=400, detail="API 키를 넣어 주세요.")
    return url, key


@app.put("/api/admin/diaries/{diary_id}/immich")
def admin_set_diary_immich(diary_id: int, payload: DiaryImmichIn, admin: User = Depends(access.require_admin),
                           _=Depends(check_csrf), db: Session = Depends(get_db)):
    """Save this diary's own Immich URL/key (the key is never shown again). Switching the photo source to 'own Immich' is separate."""
    d = db.get(Diary, diary_id)
    if not d:
        raise HTTPException(status_code=404, detail="일기장을 찾을 수 없습니다.")
    url, key = _diary_immich_input(diary_id, payload)
    immich_scope.save_keys(db, diary_id, url, key)
    access.log_admin(db, admin.username, "일기장 전용 Immich", f"{d.name}: {url}" + (" · 키 바꿈" if payload.api_key.strip() else ""))
    db.commit()
    return {"ok": True, "own_immich": _own_immich_out(diary_id)}


@app.post("/api/admin/diaries/{diary_id}/immich/test")
async def admin_test_diary_immich(diary_id: int, payload: DiaryImmichIn, admin: User = Depends(access.require_admin),
                                  _=Depends(check_csrf)):
    url, key = _diary_immich_input(diary_id, payload)
    return await _test_immich(url, key)


@app.delete("/api/admin/diaries/{diary_id}/immich")
def admin_delete_diary_immich(diary_id: int, admin: User = Depends(access.require_admin),
                              _=Depends(check_csrf), db: Session = Depends(get_db)):
    d = db.get(Diary, diary_id)
    if not d:
        raise HTTPException(status_code=404, detail="일기장을 찾을 수 없습니다.")
    if _photo_src(d) == access.OWN_IMMICH:
        raise HTTPException(status_code=400, detail="사진 출처가 '전용 Immich'인 동안에는 지울 수 없어요. 먼저 사진 출처를 바꿔 주세요.")
    immich_scope.save_keys(db, diary_id, None, None)
    access.log_admin(db, admin.username, "일기장 전용 Immich 지우기", d.name)
    db.commit()
    return {"ok": True}


class GoogleKeyIn(BaseModel):
    key_json: str = Field(max_length=20_000)


def _reset_google_creds():
    gcal._creds = None
    gdrive._creds = None


@app.put("/api/admin/connections/google")
def admin_set_google(payload: GoogleKeyIn, admin: User = Depends(access.require_admin), _=Depends(check_csrf),
                     db: Session = Depends(get_db)):
    """Upload the Google service account key (JSON). Stored as a server-only readable file and never sent back to the UI."""
    import json as _json
    try:
        data = _json.loads(payload.key_json)
    except ValueError:
        raise HTTPException(status_code=400, detail="키 파일(JSON) 내용이 올바르지 않아요.")
    if not isinstance(data, dict) or data.get("type") != "service_account" or not data.get("client_email") \
            or "PRIVATE KEY" not in str(data.get("private_key", "")):
        raise HTTPException(status_code=400, detail="구글 '서비스 계정' 키 파일이 아니에요. 클라우드 콘솔 → 서비스 계정 → 키 → JSON 으로 받은 파일을 올려 주세요.")
    vault.write_file(gcal.SA_FILE, _json.dumps(data))      # Server-only readable file, sealed when FD_DATA_KEY is set
    _reset_google_creds()
    access.log_admin(db, admin.username, "구글 키 올리기", data.get("client_email", ""))
    db.commit()
    return _google_status()


@app.delete("/api/admin/connections/google")
def admin_delete_google(admin: User = Depends(access.require_admin), _=Depends(check_csrf), db: Session = Depends(get_db)):
    try:
        Path(gcal.SA_FILE).unlink()
    except FileNotFoundError:
        pass
    _reset_google_creds()
    access.log_admin(db, admin.username, "구글 키 지우기", "")
    db.commit()
    return _google_status()


@app.post("/api/admin/connections/google/test")
async def admin_test_google(admin: User = Depends(access.require_admin), _=Depends(check_csrf)):
    """Only checks whether Google login (getting a token) works with the key. Calendar/folder sharing is checked per diary."""
    if not gcal.sa_ready():
        raise HTTPException(status_code=400, detail="키 파일이 아직 없어요.")
    try:
        await gdrive._token()
    except HTTPException as exc:
        raise HTTPException(status_code=502, detail=f"구글 로그인에 실패했어요: {exc.detail}")
    return {"ok": True, **_google_status()}


@app.get("/api/admin/client-ip")
def admin_client_ip(request: Request, admin: User = Depends(access.require_admin)):
    """For checking TRUSTED_PROXIES: the client address as seen by the server. If client_ip shows your phone/PC address, it is set correctly."""
    return {
        "peer": request.client.host if request.client else None,
        "x_forwarded_for": request.headers.get("x-forwarded-for"),
        "x_real_ip": request.headers.get("x-real-ip"),
        "client_ip": client_ip(request),
    }


# ----- Accounts -----

@app.post("/api/admin/users")
def admin_create_user(payload: AdminUserCreate, admin: User = Depends(access.require_admin),
                      _=Depends(check_csrf), db: Session = Depends(get_db)):
    username = payload.username.strip()
    if not USERNAME_RE.match(username):
        raise HTTPException(status_code=400, detail="아이디는 영문·숫자와 . _ - 만 써서 3자 이상으로 입력해 주세요.")
    display = _clean_name(payload.display_name, "표시", 80)
    if payload.role not in MANAGED_ROLES:
        raise HTTPException(status_code=400, detail="역할은 '일기 쓰기' 또는 '보기만' 중에서 골라 주세요.")
    if len(payload.password) < MIN_PASSWORD:
        raise HTTPException(status_code=400, detail=f"비밀번호는 {MIN_PASSWORD}자 이상이어야 합니다.")
    if db.scalar(select(User).where(User.username == username)):
        raise HTTPException(status_code=400, detail="이미 있는 아이디입니다.")
    u = User(username=username, display_name=display, role=payload.role,
             password_hash=hash_password(payload.password), is_active=True)
    db.add(u)
    db.flush()
    access.log_admin(db, admin.username, "계정 만들기", f"{username} ({display}, {payload.role})")
    db.commit()
    return {"id": u.id}


@app.put("/api/admin/users/{user_id}")
def admin_update_user(user_id: int, payload: AdminUserUpdate, admin: User = Depends(access.require_admin),
                      _=Depends(check_csrf), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="계정을 찾을 수 없습니다.")
    data = payload.model_dump(exclude_unset=True)
    changes = []
    if "display_name" in data:
        name = _clean_name(data["display_name"], "표시", 80)
        if name != u.display_name:
            changes.append(f"이름 {u.display_name} → {name}")
            u.display_name = name
    if data.get("role") is not None and data["role"] != u.role:
        if u.role == "admin":
            raise HTTPException(status_code=400, detail="어드민 계정의 역할은 바꿀 수 없습니다.")
        if data["role"] not in MANAGED_ROLES:
            raise HTTPException(status_code=400, detail="역할은 '일기 쓰기' 또는 '보기만' 중에서 골라 주세요.")
        changes.append(f"역할 {u.role} → {data['role']}")
        u.role = data["role"]
    if data.get("can_changelog") is not None and bool(data["can_changelog"]) != bool(u.can_changelog):
        u.can_changelog = bool(data["can_changelog"])
        changes.append("변경 기록 보기 켬" if u.can_changelog else "변경 기록 보기 끔")
    if data.get("is_active") is not None and bool(data["is_active"]) != bool(u.is_active):
        if u.id == admin.id:
            raise HTTPException(status_code=400, detail="자기 자신은 비활성화할 수 없습니다.")
        changes.append("활성화" if data["is_active"] else "비활성화")
        u.is_active = bool(data["is_active"])
        if not u.is_active:
            end_all_sessions(db, u.id)              # Deactivating ends sessions on all devices immediately
    if data.get("password"):
        if len(data["password"]) < MIN_PASSWORD:
            raise HTTPException(status_code=400, detail=f"비밀번호는 {MIN_PASSWORD}자 이상이어야 합니다.")
        u.password_hash = hash_password(data["password"])
        n = end_all_sessions(db, u.id)              # Changing the password ends all existing sessions of that user
        changes.append("비밀번호 다시 정함" + (f" (로그인 {n}곳 끊음)" if n else ""))
    if changes:
        access.log_admin(db, admin.username, "계정 수정", f"{u.username}: " + ", ".join(changes))
        db.commit()
    return {"ok": True, "changed": bool(changes)}


# ----- Groups -----

def _check_members(db: Session, ids: list[int]) -> list[int]:
    ids = sorted(set(ids))
    if not ids:
        return []
    rows = db.scalars(select(User).where(User.id.in_(ids))).all()
    if len(rows) != len(ids):
        raise HTTPException(status_code=400, detail="없는 계정이 들어 있습니다.")
    if any(u.role == "admin" for u in rows):
        raise HTTPException(status_code=400, detail="어드민 계정은 그룹에 넣을 수 없습니다.")
    return ids


def _core_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(FamilyGroup).where(FamilyGroup.is_core.is_(True))) or 0


def _usernames(db: Session) -> dict[int, str]:
    return {u.id: u.username for u in db.scalars(select(User)).all()}


@app.post("/api/admin/groups")
def admin_create_group(payload: AdminGroupCreate, admin: User = Depends(access.require_admin),
                       _=Depends(check_csrf), db: Session = Depends(get_db)):
    name = _clean_name(payload.name, "그룹", 60)
    if db.scalar(select(FamilyGroup).where(FamilyGroup.name == name)):
        raise HTTPException(status_code=400, detail="같은 이름의 그룹이 있습니다.")
    ids = _check_members(db, payload.member_ids)
    g = FamilyGroup(name=name, is_core=bool(payload.is_core), photo_info=bool(payload.photo_info))
    db.add(g)
    db.flush()
    for uid in ids:
        db.add(GroupMember(group_id=g.id, user_id=uid))
    names = _usernames(db)
    access.log_admin(db, admin.username, "그룹 만들기",
                     f"{name}" + (" (변경 기록 보기)" if g.is_core else "") + (": " + ", ".join(names[i] for i in ids) if ids else ""))
    db.commit()
    return {"id": g.id}


@app.put("/api/admin/groups/{group_id}")
def admin_update_group(group_id: int, payload: AdminGroupUpdate, admin: User = Depends(access.require_admin),
                       _=Depends(check_csrf), db: Session = Depends(get_db)):
    g = db.get(FamilyGroup, group_id)
    if not g:
        raise HTTPException(status_code=404, detail="그룹을 찾을 수 없습니다.")
    data = payload.model_dump(exclude_unset=True)
    changes = []
    if data.get("name") is not None:
        name = _clean_name(data["name"], "그룹", 60)
        if name != g.name:
            if db.scalar(select(FamilyGroup).where(FamilyGroup.name == name, FamilyGroup.id != g.id)):
                raise HTTPException(status_code=400, detail="같은 이름의 그룹이 있습니다.")
            changes.append(f"이름 {g.name} → {name}")
            g.name = name
    if data.get("is_core") is not None and bool(data["is_core"]) != bool(g.is_core):
        changes.append("변경 기록 보기 켬" if data["is_core"] else "변경 기록 보기 끔")
        g.is_core = bool(data["is_core"])
    if data.get("photo_info") is not None and bool(data["photo_info"]) != bool(g.photo_info):
        changes.append("사진 위치·인물 다 보기 " + ("켬" if data["photo_info"] else "끔"))
        g.photo_info = bool(data["photo_info"])
    if data.get("member_ids") is not None:
        new_ids = set(_check_members(db, data["member_ids"]))
        old_ids = set(db.scalars(select(GroupMember.user_id).where(GroupMember.group_id == g.id)).all())
        names = _usernames(db)
        added, removed = sorted(new_ids - old_ids), sorted(old_ids - new_ids)
        if added or removed:
            for uid in removed:
                for gm in db.scalars(select(GroupMember).where(GroupMember.group_id == g.id, GroupMember.user_id == uid)).all():
                    db.delete(gm)
            for uid in added:
                db.add(GroupMember(group_id=g.id, user_id=uid))
            if added:
                changes.append("구성원 추가 " + ", ".join(names.get(i, str(i)) for i in added))
            if removed:
                changes.append("구성원 제거 " + ", ".join(names.get(i, str(i)) for i in removed))
    if changes:
        access.log_admin(db, admin.username, "그룹 수정", f"{g.name}: " + "; ".join(changes))
        db.commit()
    return {"ok": True, "changed": bool(changes)}


@app.delete("/api/admin/groups/{group_id}")
def admin_delete_group(group_id: int, admin: User = Depends(access.require_admin),
                       _=Depends(check_csrf), db: Session = Depends(get_db)):
    g = db.get(FamilyGroup, group_id)
    if not g:
        raise HTTPException(status_code=404, detail="그룹을 찾을 수 없습니다.")
    if db.scalar(select(func.count()).select_from(DiaryGroupLimit).where(DiaryGroupLimit.group_id == g.id)) or \
       db.scalar(select(func.count()).select_from(DiaryGroup).where(DiaryGroup.group_id == g.id)):
        raise HTTPException(status_code=400, detail="일기장에 연결된 그룹은 지울 수 없습니다. 먼저 일기장에서 연결을 빼 주세요.")
    for gm in db.scalars(select(GroupMember).where(GroupMember.group_id == g.id)).all():
        db.delete(gm)
    db.execute(delete(EntryAudience).where(EntryAudience.group_id == g.id))   # So a new group with the same ID does not inherit old audience settings
    access.log_admin(db, admin.username, "그룹 지우기", g.name)
    db.delete(g)
    db.commit()
    return {"ok": True}


# ----- Diaries -----

def _check_owner(db: Session, owner_id: int) -> int:
    u = db.get(User, owner_id)
    if not u or u.role != "editor":
        raise HTTPException(status_code=400, detail="일기장 주인은 '일기 쓰기' 계정만 될 수 있습니다.")
    return u.id


def _check_links(db: Session, links: list[DiaryLinkIn]) -> dict[int, bool]:
    out: dict[int, bool] = {}
    for l in links:
        out[l.group_id] = bool(l.can_edit)
    if out:
        found = set(db.scalars(select(FamilyGroup.id).where(FamilyGroup.id.in_(list(out)))).all())
        if found != set(out):
            raise HTTPException(status_code=400, detail="없는 그룹이 들어 있습니다.")
    return out


@app.post("/api/admin/diaries")
def admin_create_diary(payload: AdminDiaryCreate, admin: User = Depends(access.require_admin),
                       _=Depends(check_csrf), db: Session = Depends(get_db)):
    name = _clean_name(payload.name, "일기장", 80)
    if db.scalar(select(Diary).where(Diary.name == name)):
        raise HTTPException(status_code=400, detail="같은 이름의 일기장이 있습니다.")
    links = _check_links(db, payload.links)
    owner = _check_owner(db, payload.owner_id) if payload.owner_id else None
    d = Diary(name=name, owner_id=owner, title=name, subtitle="",
              photo_source=_default_photo_src(db, db.get(User, owner) if owner else None))
    db.add(d)
    db.flush()
    _copy_diary_settings(db, None, d)        # 4 default labels and calendar settings
    gnames = dict(db.execute(select(FamilyGroup.id, FamilyGroup.name)).all())
    for gid, ce in links.items():
        db.add(DiaryGroup(diary_id=d.id, group_id=gid, can_edit=ce))
        db.add(DiaryGroupLimit(diary_id=d.id, group_id=gid, can_edit=ce))
    access.log_admin(db, admin.username, "일기장 만들기",
                     name + (": " + ", ".join(f"{gnames[g]}({'함께 쓰기' if ce else '보기'})" for g, ce in links.items()) if links else ""))
    db.commit()
    return {"id": d.id}


@app.put("/api/admin/diaries/{diary_id}")
def admin_update_diary(diary_id: int, payload: AdminDiaryUpdate, admin: User = Depends(access.require_admin),
                       _=Depends(check_csrf), db: Session = Depends(get_db)):
    d = db.get(Diary, diary_id)
    if not d:
        raise HTTPException(status_code=404, detail="일기장을 찾을 수 없습니다.")
    data = payload.model_dump(exclude_unset=True)
    changes = []
    if data.get("name") is not None:
        name = _clean_name(data["name"], "일기장", 80)
        if name != d.name:
            if db.scalar(select(Diary).where(Diary.name == name, Diary.id != d.id)):
                raise HTTPException(status_code=400, detail="같은 이름의 일기장이 있습니다.")
            changes.append(f"이름 {d.name} → {name}")
            d.name = name
    if data.get("calendar_ids") is not None:
        raw = [c for c in re.split(r"[,\s]+", data["calendar_ids"]) if c.strip()]
        ids = gcal.parse_ids(data["calendar_ids"])
        if len(ids) != len(set(raw)):
            raise HTTPException(status_code=400, detail="캘린더 ID 모양이 올바르지 않아요. (예: abc@gmail.com, xxxx@group.calendar.google.com)")
        if len(ids) > 5:
            raise HTTPException(status_code=400, detail="캘린더는 일기장마다 5개까지 연결할 수 있어요.")
        new_val = ",".join(ids)
        if new_val != ",".join(gcal.parse_ids(d.calendar_ids)):
            changes.append("캘린더 " + (new_val or "연결 해제"))
            d.calendar_ids = new_val
    if data.get("drive_folder") is not None:
        fid = gdrive.parse_folder(data["drive_folder"])
        if data["drive_folder"].strip() and not fid:
            raise HTTPException(status_code=400, detail="구글 드라이브 폴더 링크가 올바르지 않아요. (예: https://drive.google.com/drive/folders/...)")
        if fid != gdrive.parse_folder(d.drive_folder):
            changes.append("드라이브 폴더 " + (fid or "연결 해제"))
            d.drive_folder = fid
            db.execute(delete(DriveMedia).where(DriveMedia.diary_id == d.id))   # Delete the old folder list right away
            db.execute(delete(DriveSync).where(DriveSync.diary_id == d.id))
    if data.get("photo_source") is not None:
        src = data["photo_source"]
        if src not in PHOTO_SOURCES:
            raise HTTPException(status_code=400, detail="사진 출처가 올바르지 않습니다.")
        if src == "gdrive" and not gdrive.parse_folder(d.drive_folder):
            raise HTTPException(status_code=400, detail="구글 드라이브를 고르려면 폴더 링크를 함께 넣어 주세요.")
        if src == access.OWN_IMMICH and src != _photo_src(d) and not immich_scope.diary_conf(d.id)["enabled"]:
            raise HTTPException(status_code=400, detail="전용 Immich 를 고르려면 먼저 주소와 API 키를 저장해 주세요.")
        if src != _photo_src(d):
            changes.append("사진 출처 " + {"gdrive": "구글 드라이브", "none": "사진 없음", access.OWN_IMMICH: "전용 Immich"}.get(src, "Immich"))
            d.photo_source = src
    for attr, label in (("owner_search", "주인 사진 검색"), ("owner_loc", "주인 위치"), ("owner_people", "주인 인물")):
        if data.get(attr) is not None and bool(data[attr]) != bool(getattr(d, attr)):
            setattr(d, attr, bool(data[attr]))
            changes.append(label + (" 허용" if data[attr] else " 막음"))
    for field, levels, label in (("priv_loc_max", access.PRIV_LOC, "위치 공개 한도"), ("priv_people_max", access.PRIV_PEOPLE, "인물 공개 한도")):
        v = data.get(field)
        if v is None:
            continue
        if v not in levels:
            raise HTTPException(status_code=400, detail=f"{label} 값이 올바르지 않습니다.")
        if v != getattr(d, field):
            setattr(d, field, v)
            changes.append(f"{label} {v}")
    if "owner_id" in data:
        new_owner = _check_owner(db, data["owner_id"]) if data["owner_id"] else None
        if new_owner != d.owner_id:
            unames = _usernames(db)
            changes.append(f"주인 {unames.get(d.owner_id, '없음')} → {unames.get(new_owner, '없음')}")
            d.owner_id = new_owner
    if payload.links is not None:
        new = _check_links(db, payload.links)
        old_rows = {r.group_id: r for r in db.scalars(select(DiaryGroup).where(DiaryGroup.diary_id == d.id)).all()}
        limits = {l.group_id: l for l in db.scalars(select(DiaryGroupLimit).where(DiaryGroupLimit.diary_id == d.id)).all()}
        gnames = dict(db.execute(select(FamilyGroup.id, FamilyGroup.name)).all())
        for gid, lim in limits.items():
            if gid not in new:                       # When the admin revokes permission, the link is removed too
                db.delete(lim)
                if gid in old_rows:
                    db.delete(old_rows[gid])
                changes.append(f"{gnames.get(gid)} 연결 해제")
        for gid, ce in new.items():
            lim = limits.get(gid)
            if lim is None or bool(lim.can_edit) != ce:   # Apply only what the admin changed to the actual links (keep what the owner reduced)
                changes.append(f"{gnames.get(gid)} {'연결' if lim is None else '→'}({'함께 쓰기' if ce else '보기'})")
                r = old_rows.get(gid)
                if r is None:
                    db.add(DiaryGroup(diary_id=d.id, group_id=gid, can_edit=ce))
                else:
                    r.can_edit = ce
            else:
                r = old_rows.get(gid)
                if r is not None and r.can_edit and not ce:
                    r.can_edit = False
            if lim is None:
                db.add(DiaryGroupLimit(diary_id=d.id, group_id=gid, can_edit=ce))
            else:
                lim.can_edit = ce
        db.flush()
        # Photo permission limits (photo search · location · people): toggled by the admin only. The owner can only turn them off within these
        by_gid = {l.group_id: l for l in payload.links}
        for lim in db.scalars(select(DiaryGroupLimit).where(DiaryGroupLimit.diary_id == d.id)).all():
            l = by_gid.get(lim.group_id)
            for attr in ("photo_search", "photo_loc", "photo_people"):
                setattr(lim, attr, bool(getattr(l, attr)) if l else False)
        for r in db.scalars(select(DiaryGroup).where(DiaryGroup.diary_id == d.id)).all():
            l = by_gid.get(r.group_id)
            for attr, label in (("photo_search", "사진 검색"), ("photo_loc", "위치"), ("photo_people", "인물")):
                want = bool(getattr(l, attr)) if l else False
                if bool(getattr(r, attr)) != want:
                    setattr(r, attr, want)
                    changes.append(f"{gnames.get(r.group_id)} {label} {'허용' if want else '막음'}")
    if changes:
        access.log_admin(db, admin.username, "일기장 수정", f"{d.name}: " + "; ".join(changes))
        db.commit()
    return {"ok": True, "changed": bool(changes)}


@app.delete("/api/admin/diaries/{diary_id}")
def admin_delete_diary(diary_id: int, admin: User = Depends(access.require_admin),
                       _=Depends(check_csrf), db: Session = Depends(get_db)):
    d = db.get(Diary, diary_id)
    if not d:
        raise HTTPException(status_code=404, detail="일기장을 찾을 수 없습니다.")
    if db.scalar(select(func.count()).select_from(DiaryEntry).where(DiaryEntry.diary_id == d.id)):
        raise HTTPException(status_code=400, detail="일기가 들어 있는 일기장은 지울 수 없습니다.")
    for r in db.scalars(select(DiaryGroup).where(DiaryGroup.diary_id == d.id)).all():
        db.delete(r)
    db.execute(delete(DiaryGroupLimit).where(DiaryGroupLimit.diary_id == d.id))
    db.execute(delete(DiaryLabel).where(DiaryLabel.diary_id == d.id))
    db.execute(delete(DriveMedia).where(DriveMedia.diary_id == d.id))     # The Drive list too (so nothing is left over when the ID is reused)
    db.execute(delete(DriveSync).where(DriveSync.diary_id == d.id))
    access.log_admin(db, admin.username, "일기장 지우기", d.name)
    immich_scope.save_keys(db, d.id, None, None)          # Own-Immich URL/key too
    db.delete(d)
    db.commit()
    return {"ok": True}


@app.get("/api/settings")
def get_settings(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return settings_out(db.get(UserSetting, user.id))


@app.put("/api/settings")
def put_settings(
    payload: SettingsInput,
    user: User = Depends(get_current_user),
    _=Depends(check_csrf),
    db: Session = Depends(get_db),
):
    """Anyone (including view-only accounts) changes only their own UI settings."""
    if payload.font_step not in FONT_STEPS or payload.bg_theme not in BG_THEMES or payload.cal_view not in CAL_VIEWS or payload.lang not in LANGS:
        raise HTTPException(status_code=400, detail="설정 값이 올바르지 않습니다.")
    row = db.get(UserSetting, user.id)
    if row is None:
        row = UserSetting(user_id=user.id)
        db.add(row)
    row.font_step = payload.font_step
    row.bg_theme = payload.bg_theme
    row.cal_view = payload.cal_view
    row.lang = payload.lang
    db.commit()
    return settings_out(row)


def diary_dict(entry: DiaryEntry):
    return {
        "id": entry.id,
        "entry_date": entry.entry_date.isoformat(),
        "d_day": entry.d_day,
        "title": entry.title,
        "categories": labels_out(entry.categories),
        "text": entry.text,
        "kind": entry.kind,
        "entry_no_in_day": entry.entry_no_in_day,
        "measurements": [{"metric": m.metric, "value": m.value, "unit": m.unit} for m in entry.measurements],
        "photos": [
            {"asset_id": p.immich_asset_id, "display_order": p.display_order,
             "media_type": p.media_type or "IMAGE", "duration": p.duration}
            for p in sorted(entry.photos, key=lambda x: x.display_order)
        ],
        "legacy_images": json.loads(entry.legacy_images_json or "[]"),
        "created_by": entry.created_by,
        "diary_id": entry.diary_id,
    }


@app.get("/api/diaries")
def list_diaries(
    start_date: date | None = None,
    end_date: date | None = None,
    kind: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    stmt = select(DiaryEntry).options(selectinload(DiaryEntry.measurements), selectinload(DiaryEntry.photos)).where(access.can_see_cond(user))
    if start_date:
        stmt = stmt.where(DiaryEntry.entry_date >= start_date)
    if end_date:
        stmt = stmt.where(DiaryEntry.entry_date <= end_date)
    if kind:
        stmt = stmt.where(DiaryEntry.kind == kind)
    entries = db.scalars(
        stmt.order_by(desc(DiaryEntry.entry_date), asc(DiaryEntry.entry_no_in_day), asc(DiaryEntry.id))
        .offset(offset)
        .limit(limit)
    ).all()
    return {"items": [diary_dict(e) for e in entries], "limit": limit, "offset": offset}


@app.get("/api/calendar/events")
async def calendar_events(
    start: date,
    end: date,
    refresh: bool = False,
    diary_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """For calendar/compose screens: only events from calendars linked to that diary whose title starts with that diary's labels.
    - Only co-writers of the diary receive them (not view-only family or other people's diaries).
    - Without a diary (all diaries), combine events from each diary I write in, using that diary's calendars and labels.
    Personal events without labels are never sent to the client."""
    if start > end:
        raise HTTPException(status_code=400, detail="시작일이 종료일보다 늦습니다.")
    if (end - start).days > 62:
        raise HTTPException(status_code=400, detail="일정 조회 기간은 최대 63일까지 가능합니다.")
    writable = access.writable_diary_ids(db, user)
    if diary_id is not None:
        if diary_id not in writable:
            raise HTTPException(status_code=403, detail="이 일기장의 구글 캘린더는 볼 수 없어요.")
        targets = [diary_id]
    else:
        targets = list(writable)
    # Read what is needed from the DB first and release the connection before waiting for Google (so a slow Google does not hold the DB connection)
    plans = []
    for did in targets:
        d = db.get(Diary, did)
        if d is not None:
            plans.append((d.name, gcal.parse_ids(d.calendar_ids), access.diary_label_keys(db, did), d.gcal_mode))
    db.close()
    items, errors, labels, seen, configured, message = [], [], [], set(), False, ""
    for d_name, cal_ids, keys, mode in plans:
        raw = await gcal.fetch_events(start, end, force=refresh, calendar_ids=cal_ids)
        if raw.get("configured"):
            configured = True
        elif not message:
            message = raw.get("message", "")
        errors += [f"{d_name}: {e}" if len(targets) > 1 else e for e in raw.get("errors", [])]
        for ev in gcal.classify_events(raw.get("items", []), keys, mode):
            k = (ev["raw_title"], ev["start"], ev["end"])     # Only once if two diaries use the same calendar
            if k not in seen:
                seen.add(k)
                items.append(ev)
        labels += [k for k in keys if k.lower() not in {x.lower() for x in labels}]
    items.sort(key=lambda x: (x["start"], x["priority"], x["raw_title"]))
    out = {"configured": configured, "items": items, "errors": errors, "labels": labels}
    if not configured:
        out["message"] = message or "구글 캘린더가 연결된 일기장이 없어요."
    return out

class BackfillInput(BaseModel):
    year: float      # Accept the raw number and validate integer/range below (to reject values such as month 0, 13 or 0.5)
    month: float
    photos: bool = True
    titles: bool = True
    overwrite: bool = False
    videos: bool = False          # Attach short videos too
    password: str = Field(max_length=MAX_PASSWORD_LEN)
    diary_id: int | None = None   # Diary to fill (empty or not writable: the first diary I can write to)

_backfill_running = False


BACKUP_KEEP = 3          # Number of backups to keep (most recent first)


def _sqlite_backup(src_path: str, dst_path: str) -> None:
    """Copy using SQLite's backup API. Copying the file alone can miss recent changes (the -wal file).
    After copying, delete old backups and keep only BACKUP_KEEP."""
    src = sqlite3.connect(src_path)
    dst = sqlite3.connect(dst_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    old = sorted(glob.glob(glob.escape(src_path) + ".bak_ui_*"), key=lambda p: (os.path.getmtime(p), p), reverse=True)
    for path in old[BACKUP_KEEP:]:
        try:
            os.remove(path)
        except OSError:
            pass

@app.post("/api/backfill/month")
async def backfill_month(
    payload: BackfillInput,
    user: User = Depends(require_write),
    _=Depends(check_csrf),
    db: Session = Depends(get_db),
):
    global _backfill_running
    # Reads the whole Immich, so core family only. For Google Drive folder diaries, co-writers of that diary are enough
    # (Calendars are also limited to those linked to that diary)
    bwritable = access.writable_diary_ids(db, user)
    btid = payload.diary_id if payload.diary_id in bwritable else (bwritable[0] if bwritable else None)
    bdiary = db.get(Diary, btid) if btid is not None else None
    if not (bdiary is not None and _photo_src(bdiary) in ("gdrive", "none")) \
            and not access.can_photo_search(db, user, btid):
        raise HTTPException(status_code=403, detail="이 기능을 쓸 수 있는 권한이 없습니다.")   # Own-Immich diaries use that diary's search permission
    bkey = f"bf:{user.id}"
    throttle_check(db, bkey)
    if not verify_password(payload.password, user.password_hash):
        throttle_record(db, [bkey])
        raise HTTPException(status_code=403, detail="비밀번호가 맞지 않습니다.")
    throttle_clear(db, bkey)
    if not (payload.photos or payload.titles):
        raise HTTPException(status_code=400, detail="사진 또는 제목 중 하나를 고르세요.")
    try:
        valid = (
            math.isfinite(payload.year) and math.isfinite(payload.month)
            and payload.year == int(payload.year) and payload.month == int(payload.month)
            and 1 <= payload.month <= 12 and 2000 <= payload.year <= 2100
        )
    except (ValueError, OverflowError):
        valid = False
    if not valid:
        raise HTTPException(status_code=400, detail="연도와 달이 올바르지 않습니다. 달은 1~12 사이의 정수여야 합니다.")
    year, month = int(payload.year), int(payload.month)
    if _backfill_running:
        raise HTTPException(status_code=409, detail="진행 중입니다. 끝난 뒤에 다시 눌러 주세요.")
    import calendar
    from datetime import date as _d
    from .config import DATABASE_URL
    db_file = DATABASE_URL.split("///", 1)[1] if "///" in DATABASE_URL else DATABASE_URL
    start = _d(year, month, 1)
    end = _d(year, month, calendar.monthrange(year, month)[1])
    end = min(end, _d.today())
    stamp = datetime.now(ZoneInfo(APP_TIMEZONE)).strftime("%Y%m%d-%H%M%S")
    backup = f"{db_file}.bak_ui_{stamp}_{year}{month:02d}"
    n = 2
    while os.path.exists(backup):        # Do not overwrite when created again within the same second
        backup = f"{db_file}.bak_ui_{stamp}-{n}_{year}{month:02d}"
        n += 1
    _backfill_running = True
    try:
        try:
            await asyncio.to_thread(_sqlite_backup, db_file, backup)
        except Exception:
            log.exception("Auto diary: backup failed (%s)", backup)
            raise HTTPException(status_code=500, detail="백업에 실패해서 실행하지 않았습니다. 서버 로그를 확인해 주세요.")
        try:
            report = await run_month(db, start, end, payload.photos, payload.titles, payload.overwrite, user, payload.videos, payload.diary_id)
        except HTTPException:
            db.rollback()
            raise                                       # Immich errors etc.: messages already prepared for the UI
        except RuntimeError as exc:
            db.rollback()
            # Only show messages created by run_month itself (e.g. no writable diary) as is
            raise HTTPException(status_code=400, detail=f"실행하지 않았습니다: {exc}")
        except Exception:
            db.rollback()
            log.exception("Auto diary failed %s-%02d (backup %s)", year, month, backup)
            raise HTTPException(status_code=500, detail="실패해서 바뀐 내용은 저장하지 않았습니다. 서버 로그를 확인해 주세요.")
    finally:
        _backfill_running = False
    return {"ok": True, "backup": os.path.basename(backup), **report}      # Do not reveal server folder paths


@app.get("/api/timeline")
def timeline(request: Request, limit: int | None = Query(None, ge=1, le=500), diary_id: int | None = Query(None),
             user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """For the timeline: all entries in a light form (only the start of the body), newest first. Growth-only records are excluded.
    limit: at app start, fetch only the latest few dozen entries to render immediately; the full list follows (faster first screen on slow networks).
    diary_id: only that diary (used with limit)."""
    stmt = (
        select(DiaryEntry)
        .options(selectinload(DiaryEntry.measurements), selectinload(DiaryEntry.photos))
        .where(DiaryEntry.kind != "growth_only", access.can_see_cond(user))
        .order_by(desc(DiaryEntry.entry_date), asc(DiaryEntry.entry_no_in_day), asc(DiaryEntry.id))
    )
    if diary_id is not None:
        stmt = stmt.where(DiaryEntry.diary_id == diary_id)
    if limit:
        # So the last day is not cut off, include all entries of the date of the limit-th entry (keeps "same day 2/3" correct)
        cut = db.scalars(stmt.with_only_columns(DiaryEntry.entry_date).offset(limit - 1).limit(1)).first()
        if cut is not None:
            stmt = stmt.where(DiaryEntry.entry_date >= cut)
    entries = db.scalars(stmt).all()
    tags_by_entry = _tags_of(db, [e.id for e in entries])
    names = dict(db.execute(select(User.id, User.display_name)).all())
    # The audience is only revealed to people who can edit the entry (hidden from view-only family)
    editable = set(db.scalars(select(DiaryEntry.id).where(access.can_edit_cond(user))).all()) if user.role == "editor" else set()
    picked: dict[int, list[int]] = {}
    custom_ids = [e.id for e in entries if e.audience == "custom" and e.id in editable]
    for i in range(0, len(custom_ids), 500):
        for eid, gid in db.execute(select(EntryAudience.entry_id, EntryAudience.group_id)
                                   .where(EntryAudience.entry_id.in_(custom_ids[i:i + 500]))).all():
            picked.setdefault(eid, []).append(gid)
    items = []
    for e in entries:
        text = e.text or ""
        ordered = sorted(e.photos, key=lambda x: x.display_order)
        photos = [p.immich_asset_id for p in ordered]
        items.append(
            {
                "id": e.id,
                "entry_date": e.entry_date.isoformat(),
                "d_day": e.d_day,
                "title": e.title,
                "categories": labels_out(e.categories),
                "preview": text[:200],
                "has_more": len(text) > 200,
                "measurements": [{"metric": m.metric, "value": m.value, "unit": m.unit} for m in e.measurements],
                "photo_count": len(photos),
                "cover_photos": photos[:4],
                "cover_videos": [{"asset_id": p.immich_asset_id, "media_type": "VIDEO", "duration": p.duration}
                                 for p in ordered[:4] if p.media_type == "VIDEO"],
                "tags": tags_by_entry.get(e.id, []),
                "diary_id": e.diary_id,
                "lock": e.audience == "private",          # 'Only me' entries are visible to the author only, so revealing it is fine
                "author": names.get(e.created_by) if e.created_by else None,
                "audience": {"mode": e.audience or "diary", "group_ids": sorted(picked.get(e.id, []))} if e.id in editable else None,
                "can_delete": bool(user.role == "editor" and e.created_by == user.id),   # Delete several entries from the calendar list
            }
        )
    # Large list, so skip FastAPI's automatic conversion (jsonable_encoder: per-item checks) and send JSON directly
    out = {"items": items, "total": len(items)}
    if limit:
        # When sending only the first part, also send the total count per diary (so "N entries" shows before the rest arrives)
        cnt = db.execute(
            select(DiaryEntry.diary_id, func.count(DiaryEntry.id))
            .where(DiaryEntry.kind != "growth_only", access.can_see_cond(user))
            .group_by(DiaryEntry.diary_id)
        ).all()
        out["counts"] = {str(d): n for d, n in cnt}
        out["partial"] = True
    return _json_cached(request, out)


def _photo_rows_stmt(order: str, user: User):
    day_order = asc(DiaryEntry.entry_date) if order == "asc" else desc(DiaryEntry.entry_date)
    return (
        select(EntryPhoto.immich_asset_id, EntryPhoto.entry_id, DiaryEntry.entry_date, EntryPhoto.media_type, EntryPhoto.duration)
        .join(DiaryEntry, DiaryEntry.id == EntryPhoto.entry_id)
        .where(DiaryEntry.kind != "growth_only", access.can_see_cond(user))
        .order_by(day_order, asc(DiaryEntry.entry_no_in_day), asc(DiaryEntry.id), asc(EntryPhoto.display_order))
    )


def _photo_count_stmt(user: User):
    return (
        select(func.count())
        .select_from(EntryPhoto)
        .join(DiaryEntry, DiaryEntry.id == EntryPhoto.entry_id)
        .where(DiaryEntry.kind != "growth_only", access.can_see_cond(user))
    )


def _photo_items(rows):
    out = []
    for a, eid, d, mt, dur in rows:
        item = {"asset_id": a, "entry_id": eid, "entry_date": d.isoformat()}
        if mt == "VIDEO":
            item.update({"media_type": "VIDEO", "duration": dur})
        out.append(item)
    return out


@app.get("/api/photos")
def list_photos(
    request: Request,
    order: str = "desc",
    month: str | None = None,
    limit: int = Query(60, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    diary_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """For the photos tab: photos attached to entries, one by one, by date (newest first by default). month=YYYY-MM limits to that month; diary_id to that diary."""
    stmt, count_stmt = _photo_rows_stmt(order, user), _photo_count_stmt(user)
    if diary_id is not None:
        stmt, count_stmt = stmt.where(DiaryEntry.diary_id == diary_id), count_stmt.where(DiaryEntry.diary_id == diary_id)
    if month:
        try:
            if not re.match(r"^\d{4}-\d{2}$", month):
                raise ValueError
            y, mo = int(month[:4]), int(month[5:])
            start = date(y, mo, 1)
            end = date(y + (mo == 12), mo % 12 + 1, 1)
        except ValueError:
            raise HTTPException(status_code=400, detail="월 형식이 올바르지 않습니다. (예: 2020-01)")
        stmt = stmt.where(DiaryEntry.entry_date >= start).where(DiaryEntry.entry_date < end)
        count_stmt = count_stmt.where(DiaryEntry.entry_date >= start).where(DiaryEntry.entry_date < end)
    total = db.scalar(count_stmt) or 0
    rows = db.execute(stmt.offset(offset).limit(limit)).all()
    return _json_cached(request, {"items": _photo_items(rows), "total": total, "offset": offset, "limit": limit})


@app.get("/api/photos/months")
def photo_months(
    request: Request,
    order: str = "desc",
    diary_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """For quick navigation in the photos tab: photo count per month (a very light list)."""
    stmt = (
        select(DiaryEntry.entry_date, func.count())
        .select_from(EntryPhoto)
        .join(DiaryEntry, DiaryEntry.id == EntryPhoto.entry_id)
        .where(DiaryEntry.kind != "growth_only", access.can_see_cond(user))
    )
    if diary_id is not None:
        stmt = stmt.where(DiaryEntry.diary_id == diary_id)
    rows = db.execute(stmt.group_by(DiaryEntry.entry_date)).all()
    counts: dict[str, int] = {}
    for d, c in rows:
        ym = d.isoformat()[:7]
        counts[ym] = counts.get(ym, 0) + c
    keys = sorted(counts, reverse=(order != "asc"))
    return _json_cached(request, {"items": [{"ym": k, "count": counts[k]} for k in keys], "total": sum(counts.values())})


SEARCH_TOKEN_RE = re.compile(r"&&|\|\||%[ptlcsdkaPTLCSDKA]|#")
PHOTO_SEARCH_PAGE = 60      # Photo search: items shown per page (|| searches are capped at this)
DIARY_SEARCH_PAGE = 20      # Entry search: entries shown per page (|| searches are capped at this)


def parse_query_groups(q: str) -> list[list[tuple[str, str]]]:
    """Split a query into 'OR (||)' groups. All conditions inside a group must match (&& binds tighter than ||: A && B || C = (A && B) || C).
    e.g. '%p Chulsoo && %l Seoul || %p Younghee' → [[('p','Chulsoo'), ('l','Seoul')], [('p','Younghee')]]"""
    groups = []
    for chunk in re.split(r"\|\|", q):
        terms, _mode = parse_photo_query(chunk)
        if terms:
            groups.append(terms)
    return groups


async def _search_cond(q: str, db: Session, level: str, user: User, diary_id: int | None):
    """Query → (condition or None, 'and'/'or', ignored parts, notices). All conditions within a group must match (and); any group may match (or)."""
    gconds, ignored, notes = [], [], []
    groups = parse_query_groups(q)
    for g in groups:
        c, ign, nts = await _build_search_conds(g, db, level, user, diary_id)
        ignored += ign
        notes += nts
        if c:
            gconds.append(and_(*c))
    mode = "or" if len(gconds) > 1 else "and"
    if not gconds:
        return None, mode, ignored, notes
    return (gconds[0] if len(gconds) == 1 else or_(*gconds)), mode, ignored, notes


def parse_photo_query(q: str):
    """Split a query into a list of (kind, value) and the and/or mode.
    kinds: any (title+body) / t (title) / c (body) / p (person) / l (place) / s (smart search) / tag (tag)
          d (diary name) / k (label) / a (audience: group name or 'only me')
    e.g. '%t birthday && %c cake' → [('t','birthday'), ('c','cake')], 'and'"""
    terms: list[tuple[str, str]] = []
    mode = "and"
    kind = "any"
    last = 0

    def add(kind_: str, text: str):
        text = text.strip()
        if not text:
            return
        if kind_ == "tag":
            parts = re.split(r"\s+", text, maxsplit=1)
            terms.append(("tag", parts[0]))
            if len(parts) > 1 and parts[1].strip():
                terms.append(("any", parts[1].strip()))
        else:
            terms.append((kind_, text))

    for mt in SEARCH_TOKEN_RE.finditer(q):
        add(kind, q[last:mt.start()])
        tok = mt.group(0)
        if tok == "||":
            mode, kind = "or", "any"
        elif tok == "&&":
            kind = "any"
        elif tok == "#":
            kind = "tag"
        else:
            kind = tok[1].lower()
        last = mt.end()
    add(kind, q[last:])
    return terms, mode


_SET_CACHE: dict[str, tuple[float, object]] = {}
SET_CACHE_TTL = 600          # How long (s) to remember photo lists found by people/place: makes 'more' and repeated searches faster
PLACE_LIST_TTL = 3600        # How long (s) to remember Immich's place name list


def _cache_get(key: str, ttl: float):
    hit = _SET_CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    return None


def _cache_put(key: str, value) -> None:
    if len(_SET_CACHE) >= 60:
        _SET_CACHE.pop(min(_SET_CACHE, key=lambda k: _SET_CACHE[k][0]), None)
    _SET_CACHE[key] = (time.time(), value)


async def _immich_asset_ids(client, extra: dict, max_pages: int = 60) -> set[str]:
    """Page through Immich metadata search to the end, collecting photo IDs only."""
    ids: set[str] = set()
    page = 1
    for _ in range(max_pages):
        body = {"size": 1000, "page": page, "withExif": False, **extra}
        payload = (await client.request("POST", "/search/metadata", json=body)).json()
        assets = payload.get("assets") if isinstance(payload, dict) else None
        if not isinstance(assets, dict):
            break
        for a in assets.get("items") or []:
            if isinstance(a, dict) and a.get("id") and not a.get("isTrashed"):
                ids.add(a["id"])
        nxt = assets.get("nextPage")
        if not nxt:
            break
        try:
            page = int(nxt)
        except (TypeError, ValueError):
            break
    return ids


async def _person_assets(name: str, conn: int | None = None) -> dict:
    """Photo IDs in which Immich people whose names contain name appear ({"found": whether such a person exists, "assets": photo IDs}).
    conn: own-Immich diary ID (None for the default Immich)."""
    key = f"p:{conn or 0}:" + name.lower()
    hit = _cache_get(key, SET_CACHE_TTL)
    if hit is not None:
        return hit
    client = immich_scope.client(conn)
    people = await client.people()
    ids = [p["id"] for p in people if isinstance(p, dict) and p.get("id") and name.lower() in str(p.get("name") or "").lower()]
    assets: set[str] = set()
    for pid in ids[:5]:
        assets |= await _immich_asset_ids(client, {"personIds": [pid]})
    res = {"found": bool(ids), "assets": assets}
    _cache_put(key, res)
    return res


async def _place_values(client, kind: str, conn: int | None = None) -> list[str]:
    key = f"plist:{conn or 0}:" + kind
    hit = _cache_get(key, PLACE_LIST_TTL)
    if hit is not None:
        return hit
    r = (await client.request("GET", "/search/suggestions", params={"type": kind})).json()
    vals = [v for v in r if isinstance(v, str) and v] if isinstance(r, list) else []
    _cache_put(key, vals)
    return vals


async def _place_assets(text: str, conn: int | None = None) -> dict:
    """Photo IDs taken in places whose country/state/city name contains text (compared with the address text stored in Immich: if localized to Korean, search in Korean)."""
    key = f"l:{conn or 0}:" + text.lower()
    hit = _cache_get(key, SET_CACHE_TTL)
    if hit is not None:
        return hit
    client = immich_scope.client(conn)
    matches = []
    for kind in ("country", "state", "city"):
        for v in await _place_values(client, kind, conn):
            if text.lower() in v.lower():
                matches.append((kind, v))
    assets: set[str] = set()
    for kind, v in matches[:12]:
        assets |= await _immich_asset_ids(client, {kind: v})
    res = {"found": bool(matches), "assets": assets}
    _cache_put(key, res)
    return res


def _audience_cond(db: Session, user: User, value: str, notes: list[str]):
    """%a audience search. The audience is only revealed to people who can edit, so search only within entries I can edit."""
    if not value:
        return false()
    editable = access.can_edit_cond(user)
    if value in ("나만", "나", "private"):
        return and_(editable, DiaryEntry.audience == "private")
    gids = list(db.scalars(select(FamilyGroup.id).where(FamilyGroup.name.contains(value, autoescape=True))).all())
    if not gids:
        notes.append(f"%a {value}: 이름에 '{value}' 가 들어간 그룹이 없어요")
        return false()
    # Whether the group can see this entry: co-write link / (default entries) default-audience link / (chip entries) chosen group that is still linked
    link = lambda *extra: DiaryEntry.diary_id.in_(select(DiaryGroup.diary_id).where(DiaryGroup.group_id.in_(gids), *extra))
    picked = (
        select(EntryAudience.id)
        .join(DiaryGroup, DiaryGroup.group_id == EntryAudience.group_id)
        .where(EntryAudience.entry_id == DiaryEntry.id, DiaryGroup.diary_id == DiaryEntry.diary_id,
               EntryAudience.group_id.in_(gids))
        .correlate(DiaryEntry).exists()
    )
    return and_(editable, DiaryEntry.audience != "private", or_(
        link(DiaryGroup.can_edit.is_(True)),
        and_(DiaryEntry.audience == "diary", link(DiaryGroup.default_on.is_(True))),
        and_(DiaryEntry.audience == "custom", picked),
    ))


def _info_diaries(db: Session, user: User, diary_id: int | None, pconn: int | None, kind: str) -> list[int]:
    """Diaries where %p and %l can be used: where location (at least coarse) and people are visible to this person.
    With a current diary, only that one (group permission + audience); for all diaries, only visible default-Immich
    diaries where the audience setting shows them (the all-diaries view follows audience settings only)."""
    key = "location" if kind == "l" else "people"
    if diary_id is not None:
        v = access.visible_diary(db, user, diary_id)
        return [v] if v is not None and access.info_level(db, user, v)[key] not in ("hide",) else []
    cands = [d for d in _visible_diary_ids(db, user) if not access.is_own_immich(db, d)]
    return [d for d in cands if access.diary_privacy(db, d)[key] != "hide"]


async def _build_search_conds(terms, db: Session, level: str, user: User, diary_id: int | None = None):
    """Turn search conditions into entry/photo conditions. level='photo' is the photos tab (each photo), 'diary' is the timeline (each entry).
    People (%p) and places (%l) fetch photo lists from Immich and keep only those overlapping photos attached to entries."""
    conds, ignored, notes = [], [], []
    linked: set[str] | None = None
    # %p and %l search the own Immich if the current diary is an own-Immich diary, otherwise (including all diaries) the default Immich
    pconn = access.photo_ctx(db, user, diary_id)
    for kind, value in terms:
        if kind == "t":
            conds.append(DiaryEntry.title.contains(value, autoescape=True))
        elif kind == "c":
            conds.append(DiaryEntry.text.contains(value, autoescape=True))
        elif kind == "any":
            conds.append(or_(DiaryEntry.title.contains(value, autoescape=True), DiaryEntry.text.contains(value, autoescape=True)))
        elif kind == "tag":
            key = tag_clean(value).lower()
            if key:
                tagged = (
                    select(EntryTag.entry_id)
                    .join(Tag, Tag.id == EntryTag.tag_id)
                    .where(or_(Tag.name_key == key, Tag.name_key.startswith(key + "/", autoescape=True)))
                )
                conds.append(DiaryEntry.id.in_(tagged))
        elif kind == "d":
            mine = _visible_diary_ids(db, user) | set(access.writable_diary_ids(db, user))   # Only names of diaries I can see
            ids = [i for i in db.scalars(select(Diary.id).where(Diary.name.contains(value, autoescape=True))).all() if i in mine]
            if not ids:
                notes.append(f"%d {value}: 이름에 '{value}' 가 들어간 일기장이 없어요")
            conds.append(DiaryEntry.diary_id.in_(ids) if ids else false())
        elif kind == "k":
            key = value.strip()
            # Wrap the stored form 'Trip,Show' with commas and check for ',Trip,' (case-insensitive for English)
            conds.append((literal(",") + DiaryEntry.categories + literal(",")).contains("," + key + ",", autoescape=True))
        elif kind == "a":
            conds.append(_audience_cond(db, user, value.strip(), notes))
        elif kind in ("p", "l") and not _info_diaries(db, user, diary_id, pconn, kind):
            notes.append(f"%{kind}: 이 일기장에서는 {'장소' if kind == 'l' else '인물'} 검색을 쓸 수 없어요")
            conds.append(false())
        elif kind in ("p", "l"):
            okd = _info_diaries(db, user, diary_id, pconn, kind)      # Only from entries of diaries that show location/people
            conds.append(DiaryEntry.diary_id.in_(okd))
            db.commit()      # Release the DB connection while waiting for Immich
            res = await (_person_assets(value, pconn) if kind == "p" else _place_assets(value, pconn))
            if not res["found"]:
                notes.append(f"%{kind} {value}: Immich에서 일치하는 {'인물을' if kind == 'p' else '장소를'} 찾지 못했어요")
                conds.append(false())
                continue
            if linked is None:
                linked = set(db.scalars(select(EntryPhoto.immich_asset_id).distinct()).all())
            ids = list(res["assets"] & linked)[:30000]
            if not ids:
                conds.append(false())
            elif level == "photo":
                conds.append(EntryPhoto.immich_asset_id.in_(ids))
            else:
                conds.append(DiaryEntry.id.in_(select(EntryPhoto.entry_id).where(EntryPhoto.immich_asset_id.in_(ids))))
        else:
            ignored.append(f"%s {value} (스마트 검색은 사진 탭에서만 쓸 수 있어요)")
    return conds, ignored, notes


def _require_photo_search(db: Session, user: User, diary_id: int | None) -> int | None:
    """Check Immich search permission → connection to use (own-Immich diary ID or None = default).
    With diary_id (a visible diary), that diary's permission; without it (all diaries), permission for the whole default Immich."""
    ctx = access.photo_ctx(db, user, diary_id)
    if not access.can_photo_search(db, user, access.visible_diary(db, user, diary_id)):
        raise HTTPException(status_code=403, detail="이 기능을 쓸 수 있는 권한이 없습니다.")
    return ctx


@app.get("/api/photos/smart")
async def smart_photos(
    q: str = Query(..., min_length=1, max_length=200),
    page: int = Query(1, ge=1),
    size: int = Query(PHOTO_SEARCH_PAGE, ge=1, le=100),
    diary_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Photos tab %s: smart search across the whole Immich (all people), also telling whether each photo is in an entry.
    If diary_id is an own-Immich diary, search that Immich (that diary's search permission); otherwise the default Immich (core family)."""
    ctx = _require_photo_search(db, user, diary_id)
    db.commit()          # Release the DB connection while waiting for Immich
    result = await immich_scope.client(ctx).smart_search(q.strip(), None, None, None, None, page, size)
    items = _smart_items(db, user, result["items"])
    return {"items": items, "nextPage": result["nextPage"], "page": page, "query": q.strip()}


SIMILAR_LIMIT = 30       # Similar photos: this many at a time
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


@app.get("/api/photos/similar")
async def similar_photos(
    asset_id: str = Query(..., max_length=64),
    diary_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Viewer ⓘ → similar photos: photos similar to this one across the whole Immich (same permission/display as smart search).
    Based on the diary the photo is attached to (that Immich for own Immich); if not attached, based on diary_id."""
    if not UUID_RE.match(asset_id):
        raise HTTPException(400, "Immich 사진만 비슷한 사진을 찾을 수 있어요.")
    ctx = access.photo_ctx(db, user, diary_id)
    if asset_id not in access.allowed_assets(db, user, [asset_id], ctx):
        raise HTTPException(403, "이 사진을 볼 수 없습니다.")
    conn = immich_scope.conn_of_asset(db, user, asset_id, ctx)
    scope = conn if conn is not None else access.visible_diary(db, user, diary_id)    # That diary for own Immich, otherwise the diary being viewed
    if scope is not None and access.is_own_immich(db, scope) != (conn is not None):
        scope = None                                     # If the diary being viewed uses another Immich, use the whole-default-Immich permission
    if not access.can_photo_search(db, user, scope):
        raise HTTPException(403, "이 기능을 쓸 수 있는 권한이 없습니다.")
    db.commit()          # Release the DB connection while waiting for Immich
    try:
        result = await immich_scope.client(conn).smart_search("", None, None, None, None, 1, SIMILAR_LIMIT + 1, query_asset_id=asset_id)
    except HTTPException as e:
        # Immich 400: no smart search embedding for this photo yet, or an older Immich that does not know queryAssetId
        if "HTTP 400" in str(e.detail):
            raise HTTPException(400, "이 사진은 비슷한 사진을 찾을 수 없어요. Immich 에서 이 사진의 스마트 검색 분석이 아직 안 됐거나, Immich 버전이 낮아요(최신 버전 필요).")
        raise
    assets = [a for a in result["items"] if a.get("id") != asset_id][:SIMILAR_LIMIT]   # Exclude the photo itself
    return {"items": _smart_items(db, user, assets)}


def _smart_items(db: Session, user: User, assets: list[dict]) -> list[dict]:
    """Immich search results → photos tab cells: whether in an entry (in_diary) and that entry's date. Photos attached only to entries you cannot see are removed."""
    ids = [a["id"] for a in assets if a.get("id")]
    linked: dict[str, tuple[int, date]] = {}
    hidden = access.hidden_assets(db, user, ids)         # Exclude photos attached only to entries I cannot see
    if ids:
        rows = db.execute(
            select(EntryPhoto.immich_asset_id, EntryPhoto.entry_id, DiaryEntry.entry_date)
            .join(DiaryEntry, DiaryEntry.id == EntryPhoto.entry_id)
            .where(DiaryEntry.kind != "growth_only", access.can_see_cond(user), EntryPhoto.immich_asset_id.in_(ids))
            .order_by(desc(DiaryEntry.entry_date), asc(DiaryEntry.id))
        ).all()
        for aid, eid, d in rows:
            linked.setdefault(aid, (eid, d))
    items = []
    for a in assets:
        aid = a.get("id")
        if not aid or aid in hidden:
            continue
        hit = linked.get(aid)
        day = hit[1] if hit else ImmichClient.asset_local_day(a)
        kind, dur = ImmichClient.media_kind(a)
        item = {
            "asset_id": aid,
            "entry_id": hit[0] if hit else None,
            "entry_date": day.isoformat() if day else None,
            "in_diary": bool(hit),
        }
        if kind == "VIDEO":                  # So it plays as a video, not a photo, in the viewer
            item.update({"media_type": "VIDEO", "duration": dur})
        items.append(item)
    return items


@app.get("/api/photos/search")
async def search_photos(
    q: str = Query(..., min_length=1, max_length=200),
    order: str = "desc",
    limit: int = Query(PHOTO_SEARCH_PAGE, ge=1, le=100),
    offset: int = Query(0, ge=0),
    diary_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Photos tab search: title (%t), body (%c) or plain text (title+body). Results are individual photos.
    && (default) means all must match, || means or. && binds first: A && B || C = (A && B) or C."""
    cond, mode, ignored, notes = await _search_cond(q, db, "photo", user, diary_id)
    if cond is None:
        return {"items": [], "total": 0, "mode": mode, "ignored": ignored, "notes": notes, "capped": False, "offset": offset, "limit": limit}
    if diary_id is not None:                  # Only within the diary being viewed
        cond = and_(cond, DiaryEntry.diary_id == diary_id)
    total = db.scalar(_photo_count_stmt(user).where(cond)) or 0
    rows = db.execute(_photo_rows_stmt(order, user).where(cond).offset(offset).limit(limit)).all()
    return {
        "items": _photo_items(rows),
        "total": total,
        "mode": mode,
        "ignored": ignored,
        "notes": notes,
        "capped": False,                     # || searches can also continue with 'more'
        "offset": offset,
        "limit": limit,
    }


@app.get("/api/timeline/search")
async def search_timeline(
    q: str = Query(..., min_length=1, max_length=200),
    limit: int = Query(DIARY_SEARCH_PAGE, ge=1, le=100),
    offset: int = Query(0, ge=0),
    diary_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Timeline search: return IDs of matching entries (including entries without photos) by title/body, newest first.
    The UI draws cards from the entry list it already has, so only IDs are sent."""
    cond, mode, ignored, notes = await _search_cond(q, db, "diary", user, diary_id)
    if cond is None:
        return {"ids": [], "total": 0, "mode": mode, "ignored": ignored, "notes": notes, "capped": False, "offset": offset, "limit": limit}
    base = and_(DiaryEntry.kind != "growth_only", access.can_see_cond(user))
    if diary_id is not None:                  # Only within the diary being viewed
        base = and_(base, DiaryEntry.diary_id == diary_id)
    total = db.scalar(select(func.count()).select_from(DiaryEntry).where(base).where(cond)) or 0
    ids = db.scalars(
        select(DiaryEntry.id).where(base).where(cond)
        .order_by(desc(DiaryEntry.entry_date), asc(DiaryEntry.entry_no_in_day), asc(DiaryEntry.id))
        .offset(offset).limit(limit)
    ).all()
    return {
        "ids": list(ids),
        "total": total,
        "mode": mode,
        "ignored": ignored,
        "notes": notes,
        "capped": False,                     # || searches can also continue with 'more'
        "offset": offset,
        "limit": limit,
    }


@app.get("/api/diaries/{entry_id}")
def get_diary(entry_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    entry = db.scalar(
        select(DiaryEntry)
        .options(selectinload(DiaryEntry.measurements), selectinload(DiaryEntry.photos))
        .where(DiaryEntry.id == entry_id, access.can_see_cond(user))
    )
    if not entry:
        raise HTTPException(status_code=404, detail="일기를 찾을 수 없습니다.")
    out = diary_dict(entry)
    out["tags"] = _tags_of(db, [entry.id]).get(entry.id, [])
    author = db.get(User, entry.created_by) if entry.created_by else None
    diary = db.get(Diary, entry.diary_id) if entry.diary_id else None
    out["author_name"] = author.display_name if author else None
    out["diary_name"] = diary.name if diary else None
    out["is_author"] = bool(entry.created_by == user.id)
    out["can_edit"] = bool(db.scalar(select(func.count()).select_from(DiaryEntry).where(DiaryEntry.id == entry.id, access.can_edit_cond(user))))
    out["can_delete"] = bool(user.role == "editor" and entry.created_by == user.id)
    if out["can_edit"]:          # The audience is only revealed to people who can edit (hidden from view-only family)
        out["audience"] = access.entry_audience_out(db, entry)
    return out


def _bulk_result(result, assets, ok_errors):
    """Read Immich's per-photo results (success / error). Return the IDs that succeeded and the failure details."""
    ok_ids, bad, seen = set(), [], set()
    if isinstance(result, list):
        for r in result:
            if not isinstance(r, dict):
                continue
            aid = r.get("id")
            seen.add(aid)
            if r.get("success") or r.get("error") in ok_errors:
                ok_ids.add(aid)
            else:
                bad.append(f"사진 {str(aid)[:8]}…: {r.get('error') or '실패'}")
    for a in assets:
        if a not in seen:
            bad.append(f"사진 {a[:8]}…: 응답 없음")
    return ok_ids, bad


async def _sync_entry_tags_to_immich(db: Session, entry_id: int) -> dict:
    """Sync entry tags to Immich tags on the entry's photos (entry → Immich direction only).
    - The entry's tags are attached to all its photos (including newly attached ones).
    - Tags removed from the entry are removed from its photos too, unless another entry uses the same tag on the same photo.
    - Removing a photo from an entry does not touch its Immich tags.
    - Immich tags never attached by an entry are never touched (only those with an attach record are removed)."""
    photos = [a for (a,) in db.execute(
        select(EntryPhoto.immich_asset_id).where(EntryPhoto.entry_id == entry_id).order_by(EntryPhoto.display_order, EntryPhoto.id)
    ).all() if not str(a).startswith("gd_")]          # Google Drive photos are not subject to Immich tags
    photo_set = set(photos)
    wanted = {key: name for name, key in db.execute(
        select(Tag.name, Tag.name_key).join(EntryTag, EntryTag.tag_id == Tag.id).where(EntryTag.entry_id == entry_id)
    ).all()}
    ledger = list(db.scalars(select(ImmichTagPush).where(ImmichTagPush.entry_id == entry_id)).all())
    out: dict = {"ok": True, "added": 0, "removed": 0, "errors": [], "warning": None}
    errors: list[str] = out["errors"]

    # (1) Photos removed from the entry: keep the Immich tag, delete only the record
    for row in ledger:
        if row.asset_id not in photo_set:
            db.delete(row)
    ledger = [r for r in ledger if r.asset_id in photo_set]
    have = {(r.asset_id, r.tag_key) for r in ledger}

    # (2) Tags removed from the entry: keep them if another entry uses the same tag on the same photo, otherwise remove from Immich too
    drop = [r for r in ledger if r.tag_key not in wanted]
    keep_elsewhere: set = set()
    if drop:
        keep_elsewhere = set(db.execute(
            select(EntryPhoto.immich_asset_id, Tag.name_key)
            .join(EntryTag, EntryTag.entry_id == EntryPhoto.entry_id)
            .join(Tag, Tag.id == EntryTag.tag_id)
            .where(
                EntryPhoto.entry_id != entry_id,
                EntryPhoto.immich_asset_id.in_({r.asset_id for r in drop}),
                Tag.name_key.in_({r.tag_key for r in drop}),
            )
        ).all())
    to_remove: list[ImmichTagPush] = []
    for r in drop:
        if (r.asset_id, r.tag_key) in keep_elsewhere:
            db.delete(r)
        else:
            to_remove.append(r)

    need_add = bool(wanted and photos)
    if not need_add and not to_remove:
        db.commit()
        return out                      # If there is nothing to do, do not connect to Immich at all
    try:
        client = immich_scope.client_for_diary(db, db.scalar(select(DiaryEntry.diary_id).where(DiaryEntry.id == entry_id)))
    except HTTPException as exc:
        errors.append(str(exc.detail))
        out["ok"] = False
        db.commit()
        return out

    verify_pair = None
    # (3) Entry tags → attach to all photos of the entry (fine if already attached)
    if need_add:
        tag_ids = None
        try:
            up = (await client.request("PUT", "/tags", json={"tags": list(wanted.values())})).json()
            tag_ids = {}
            for t in up if isinstance(up, list) else []:
                if isinstance(t, dict) and t.get("id"):
                    for k in (t.get("value"), t.get("name")):
                        if k:
                            tag_ids.setdefault(str(k).lower(), t["id"])
        except HTTPException as exc:
            errors.append(f"태그 만들기 실패: {exc.detail}")
        if tag_ids is not None:
            for key, name in wanted.items():
                tid = tag_ids.get(key)
                if not tid:
                    errors.append(f"#{name}: Immich에서 태그 번호를 받지 못했어요")
                    continue
                try:
                    res = (await client.request("PUT", f"/tags/{tid}/assets", json={"ids": photos})).json()
                except HTTPException as exc:
                    errors.append(f"#{name}: {exc.detail}")
                    continue
                ok_ids, bad = _bulk_result(res, photos, {"duplicate"})
                for aid in photos:
                    if aid not in ok_ids:
                        continue
                    if (aid, key) not in have:
                        db.add(ImmichTagPush(entry_id=entry_id, asset_id=aid, tag_key=key, tag_name=name))
                        have.add((aid, key))
                        out["added"] += 1
                    if verify_pair is None:
                        verify_pair = (aid, name)
                errors.extend(f"#{name} {b}" for b in bad)

    # (4) Tags removed from the entry → remove from the Immich photos too
    if to_remove:
        all_tags = None
        try:
            lst = (await client.request("GET", "/tags")).json()
            all_tags = {str(t.get("value") or t.get("name")).lower(): t["id"] for t in lst if isinstance(t, dict) and t.get("id")}
        except HTTPException as exc:
            errors.append(f"태그 목록을 읽지 못했어요: {exc.detail}")
        if all_tags is not None:
            by_tag: dict[str, list[ImmichTagPush]] = {}
            for r in to_remove:
                by_tag.setdefault(r.tag_key, []).append(r)
            for key, rows in by_tag.items():
                tid = all_tags.get(key)
                if not tid:             # Nothing to remove if Immich no longer has that tag
                    for r in rows:
                        db.delete(r)
                    continue
                aids = [r.asset_id for r in rows]
                try:
                    res = (await client.request("DELETE", f"/tags/{tid}/assets", json={"ids": aids})).json()
                except HTTPException as exc:
                    errors.append(f"#{rows[0].tag_name} 빼기 실패: {exc.detail}")
                    continue
                ok_ids, bad = _bulk_result(res, aids, {"not_found"})
                for r in rows:
                    if r.asset_id in ok_ids:
                        db.delete(r)
                        out["removed"] += 1
                errors.extend(f"#{rows[0].tag_name} 빼기 {b}" for b in bad)

    # (5) Check on one photo that the tag is actually visible (Immich may be slightly delayed, so check a few times)
    if verify_pair and not errors:
        aid, name = verify_pair
        found = False
        for _ in range(3):
            try:
                asset = await client.get_asset(aid)
            except HTTPException:
                found = True            # Do not warn if the check itself could not be done
                break
            for t in asset.get("tags") or []:
                if isinstance(t, dict) and str(t.get("value") or t.get("name") or "").lower() == name.lower():
                    found = True
            if found:
                break
            await asyncio.sleep(0.6)
        if not found:
            out["warning"] = "Immich가 태그를 받았다고 했지만 아직 사진에서 확인되지 않았어요. 잠시 뒤 Immich에서 확인해 주세요."
    db.commit()
    out["ok"] = not errors
    del errors[5:]
    return out


@app.post("/api/diaries/{entry_id}/tags/sync")
async def sync_entry_tags(
    entry_id: int,
    user: User = Depends(require_write),
    _=Depends(check_csrf),
    db: Session = Depends(get_db),
):
    """Called by the UI after saving an entry: syncs entry tags to Immich photos. Failures do not affect the saved entry."""
    entry = access.get_editable_entry(db, user, entry_id)
    diary = db.get(Diary, entry.diary_id) if entry.diary_id else None
    if diary is not None and (not diary.tag_sync or _photo_src(diary) not in ("immich", access.OWN_IMMICH)):   # Work/personal/Drive diaries: no Immich tags
        return {"ok": True, "added": 0, "removed": 0, "errors": [], "warning": None, "skipped": True}
    return await _sync_entry_tags_to_immich(db, entry_id)


@app.get("/api/tags")
def list_tags(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """For tag suggestions in the compose screen: used tags, most used first."""
    cnt = func.count(EntryTag.id)
    rows = db.execute(
        select(Tag.name, cnt).join(EntryTag, EntryTag.tag_id == Tag.id)
        .join(DiaryEntry, DiaryEntry.id == EntryTag.entry_id).where(access.can_see_cond(user))
        .group_by(Tag.id).order_by(cnt.desc(), Tag.name)
    ).all()
    return {"items": [{"name": n, "count": c} for n, c in rows]}


@app.post("/api/diaries")
def create_diary(
    payload: DiaryInput,
    request: Request,
    user: User = Depends(require_write),
    _=Depends(check_csrf),
    db: Session = Depends(get_db),
):
    diary_id = payload.diary_id if payload.diary_id is not None else access.default_diary_id(db, user)
    if diary_id is None:
        raise HTTPException(status_code=403, detail="일기를 쓸 수 있는 일기장이 없습니다.")
    access.check_writable_diary(db, user, diary_id)
    entry = DiaryEntry(
        entry_date=payload.entry_date,
        title=payload.title,
        categories=normalize_labels(payload.categories, access.diary_label_keys(db, diary_id)),
        text=payload.text,
        kind=payload.kind,
        d_day=payload.d_day,
        created_by=user.id,
        diary_id=diary_id,
        audience="diary",
    )
    db.add(entry)
    db.flush()
    if payload.audience is not None:
        access.set_entry_audience(db, entry, payload.audience.mode, payload.audience.group_ids)
    if payload.tags:
        _set_entry_tags(db, entry.id, payload.tags)
    if payload.measurements:
        _set_measurements(db, entry, payload.measurements)
    db.commit()
    return {"id": entry.id, "ok": True}


@app.patch("/api/diaries/{entry_id}")
def update_diary(
    entry_id: int,
    payload: DiaryUpdate,
    user: User = Depends(require_write),
    _=Depends(check_csrf),
    db: Session = Depends(get_db),
):
    entry = access.get_editable_entry(db, user, entry_id)
    data = payload.model_dump(exclude_unset=True)
    tags = data.pop("tags", None)
    new_diary = data.pop("diary_id", None)
    data.pop("audience", None)
    meas = data.pop("measurements", None)
    moved = False
    if new_diary is not None and new_diary != entry.diary_id:      # Moving to another diary changes the audience, so author only
        if entry.created_by != user.id:
            raise HTTPException(status_code=403, detail="일기장을 옮기는 것은 작성자만 할 수 있습니다.")
        access.check_writable_diary(db, user, new_diary)
        entry.diary_id = new_diary
        moved = True
    if "categories" in data:
        kept = [k for k in labels_out(entry.categories) if k in access.diary_label_keys(db, entry.diary_id, trashed=True)] if not moved else []
        data["categories"] = ",".join(filter(None, [normalize_labels(data["categories"], access.diary_label_keys(db, entry.diary_id)), *kept]))
    if payload.audience is not None:
        access.set_entry_audience(db, entry, payload.audience.mode, payload.audience.group_ids)
    elif moved and entry.audience == "custom":
        access.set_entry_audience(db, entry, "diary", None)    # The chosen groups may not exist in the target diary, so use the default
    for key in ("text", "entry_date", "kind"):      # Ignore null for non-nullable fields (otherwise a 500 error)
        if key in data and data[key] is None:
            data.pop(key)
    for key, value in data.items():
        setattr(entry, key, value)
    if tags is not None:
        _set_entry_tags(db, entry.id, tags)
    if meas is not None:
        _set_measurements(db, entry, meas)
    db.commit()
    return {"ok": True}


@app.delete("/api/diaries/{entry_id}")
def delete_diary(
    entry_id: int,
    user: User = Depends(require_write),
    _=Depends(check_csrf),
    db: Session = Depends(get_db),
):
    entry = access.get_visible_entry(db, user, entry_id)
    if entry.created_by != user.id:
        raise HTTPException(status_code=403, detail="일기는 작성자만 지울 수 있습니다.")
    _delete_entry(db, entry)
    db.commit()
    return {"ok": True}


def _delete_entry(db: Session, entry: DiaryEntry) -> None:
    # SQLite may have foreign key cascades turned off, so delete explicitly
    # (If left behind, a new entry that later gets the same ID would inherit the old audience groups/tags)
    db.execute(delete(EntryAudience).where(EntryAudience.entry_id == entry.id))
    db.execute(delete(EntryTag).where(EntryTag.entry_id == entry.id))
    db.execute(delete(ImmichTagPush).where(ImmichTagPush.entry_id == entry.id))
    db.delete(entry)          # Chip values (measurements) are deleted with it via the relationship cascade


class BulkDeleteInput(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    password: str = Field(default="", max_length=MAX_PASSWORD_LEN)


@app.post("/api/diaries/bulk-delete")
def bulk_delete_diaries(payload: BulkDeleteInput, user: User = Depends(require_write),
                        _=Depends(check_csrf), db: Session = Depends(get_db)):
    """Delete several entries selected in the calendar list at once. It cannot be undone, so the login password is checked again.
    Only entries I wrote are deleted; others (written by others, not visible, already deleted) are skipped."""
    bkey = f"del:{user.id}"
    throttle_check(db, bkey)
    if not verify_password(payload.password, user.password_hash):
        throttle_record(db, [bkey])
        raise HTTPException(status_code=403, detail="비밀번호가 맞지 않습니다.")
    throttle_clear(db, bkey)
    deleted, skipped, days = 0, 0, []
    for eid in dict.fromkeys(payload.ids):               # Only once even if the same ID is sent twice
        try:
            entry = access.get_visible_entry(db, user, eid)
        except HTTPException:
            skipped += 1
            continue
        if entry.created_by != user.id:
            skipped += 1
            continue
        days.append(entry.entry_date)
        _delete_entry(db, entry)
        deleted += 1
    if deleted:
        access.log_admin(db, user.username, "일기 여러 편 지우기",
                         f"{deleted}편 · {min(days).isoformat()}~{max(days).isoformat()}" + (f" · 건너뜀 {skipped}" if skipped else ""))
    db.commit()
    return {"ok": True, "deleted": deleted, "skipped": skipped}


def _diary_person_name(db: Session, user: User, diary_id: int | None) -> str:
    """Default person name for the photo picker. With a diary, that diary's setting (empty: '' = no default person);
    without a diary, no default person."""
    if diary_id is not None:
        visible = _visible_diary_ids(db, user) | set(access.writable_diary_ids(db, user))
        d = db.get(Diary, diary_id) if diary_id in visible else None
        if d is not None:
            return (d.default_person or "").strip()
    return ""


@app.get("/api/immich/people")
async def immich_people(diary_id: int | None = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ctx = _require_photo_search(db, user, diary_id)
    # People name list: requires people permission in that diary (or audience 'show') (for all diaries, in at least one default-Immich diary)
    vd = access.visible_diary(db, user, diary_id)
    if vd is not None:
        ok = access.info_level(db, user, vd)["people"] == "show"
    else:
        ok = any(access.info_level(db, user, x)["people"] == "show"
                 for x in _visible_diary_ids(db, user) if not access.is_own_immich(db, x))
    if not ok:
        raise HTTPException(status_code=403, detail="인물 목록을 볼 수 있는 권한이 없습니다.")
    db.commit()
    people = await immich_scope.client(ctx).people()
    return {
        "default_person_name": "",
        "items": [
            {"id": p.get("id"), "name": p.get("name"), "thumbnail": p.get("thumbnailPath")}
            for p in people
        ],
    }


@app.get("/api/immich/search")
async def immich_search(
    day: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    person_ids: list[str] | None = Query(default=None),
    all_people: bool = False,
    page: int = Query(1, ge=1),
    size: int = Query(60, ge=1, le=100),
    diary_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if day and (start_date or end_date):
        raise HTTPException(status_code=400, detail="당일 검색과 기간 검색은 동시에 지정할 수 없습니다.")
    sdiary = db.get(Diary, diary_id) if diary_id is not None else None
    if sdiary is not None and _photo_src(sdiary) == "none":
        raise HTTPException(status_code=400, detail="이 일기장은 사진 없이 글만 쓰는 일기장이에요.")
    if sdiary is not None and sdiary.photo_source == "gdrive":
        return await _drive_search(db, user, sdiary, day, start_date, end_date, page, size)
    ctx = _require_photo_search(db, user, diary_id)     # Own-Immich diary: that Immich (that diary's search permission)
    if bool(start_date) != bool(end_date):
        raise HTTPException(status_code=400, detail="기간 검색은 시작일과 종료일을 모두 지정해야 합니다.")
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=400, detail="시작일이 종료일보다 늦습니다.")
    if start_date and end_date and (end_date - start_date).days > 6:
        raise HTTPException(status_code=400, detail="사진 검색 기간은 최대 7일(시작일과 종료일 포함)까지 가능합니다.")
    client = immich_scope.client(ctx)
    used_default = False
    person_name = _diary_person_name(db, user, diary_id)       # Default person of that diary ('' = all photos)
    db.commit()          # Release the DB connection while waiting for Immich (it reopens automatically when used again below)
    if not person_ids and not all_people and person_name:
        people = await client.people()
        matches = [p for p in people if p.get("name") == person_name]
        if not matches:
            raise HTTPException(
                status_code=400,
                detail=f"기본 인물 '{person_name}'을 Immich에서 찾지 못했습니다. 일기장 설정의 기본 인물 이름을 확인하거나 전체 인물 포함을 켜 주세요.",
            )
        person_ids = [matches[0]["id"]]
        used_default = True
    result = await client.search(day, start_date, end_date, person_ids, page, size, media="all")
    items = list(result["items"])
    skipped_long = result.get("skippedLongVideos", 0)
    extra_ids: set[str] = set()
    # Immich only detects faces in one frame of a video, so most videos have no people tags.
    # So searching by the default person returns almost no videos → the first page also shows that period's videos regardless of person.
    if used_default and page == 1:
        vres = await client.search(day, start_date, end_date, None, 1, 30, media="video")
        known = {a.get("id") for a in items}
        for v in vres["items"]:
            if v.get("id") not in known:
                items.append(v)
                extra_ids.add(v.get("id"))
        skipped_long = max(skipped_long, vres.get("skippedLongVideos", 0))
        if extra_ids:
            items.sort(key=lambda a: a.get("localDateTime") or a.get("fileCreatedAt") or "")
    hidden = access.hidden_assets(db, user, [a.get("id") for a in items])
    shown = [a for a in items if a.get("id") not in hidden]
    return {
        "items": _with_media(shown),
        "nextPage": result["nextPage"],
        "page": page,
        "extraVideos": sum(1 for a in shown if a.get("id") in extra_ids),   # Number of videos shown alongside without a people tag
        "skippedLongVideos": skipped_long,
        "maxVideoSeconds": MAX_VIDEO_SECONDS,
        "search": {
            "day": str(day) if day else None,
            "start_date": str(start_date) if start_date else None,
            "end_date": str(end_date) if end_date else None,
            "person_ids": person_ids or [],
            "all_people": all_people,
        },
    }


async def _drive_search(db: Session, user: User, diary: Diary, day, start_date, end_date, page: int, size: int):
    """Photo picker for Google Drive folder diaries: find by capture date in the stored list (co-writers of the diary only)."""
    if diary.id not in access.writable_diary_ids(db, user):
        raise HTTPException(status_code=403, detail="이 일기장의 사진은 고를 수 없어요.")
    if bool(start_date) != bool(end_date):
        raise HTTPException(status_code=400, detail="기간 검색은 시작일과 종료일을 모두 지정해야 합니다.")
    if start_date and end_date and (start_date > end_date or (end_date - start_date).days > 6):
        raise HTTPException(status_code=400, detail="사진 검색 기간은 최대 7일(시작일과 종료일 포함)까지 가능합니다.")
    s, e = (day, day) if day else (start_date, end_date)
    if not s:
        raise HTTPException(status_code=400, detail="날짜를 골라 주세요.")
    await drive_index.ensure_synced(db, diary)
    rows = drive_index.find(db, diary.id, s, e)
    long_vids = [m for m in rows if m.is_video and not drive_index.video_ok(m.duration)]   # Drive videos are originals, so only short ones
    rows = [m for m in rows if m not in long_vids]
    chunk = rows[(page - 1) * size: page * size]
    items = [drive_index.as_asset(m) for m in chunk]
    hidden = access.hidden_assets(db, user, [a["id"] for a in items])
    return {
        "items": [a for a in items if a["id"] not in hidden],
        "nextPage": page + 1 if page * size < len(rows) else None,
        "page": page, "extraVideos": 0, "skippedLongVideos": len(long_vids), "maxVideoSeconds": drive_index.MAX_VIDEO_SECONDS,
        "source": "gdrive",
        "search": {"day": str(day) if day else None, "start_date": str(start_date) if start_date else None,
                   "end_date": str(end_date) if end_date else None, "person_ids": [], "all_people": True},
    }


@app.get("/api/immich/smart-search")
async def immich_smart_search(
    q: str = Query(..., min_length=1, max_length=200),
    day: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    person_ids: list[str] | None = Query(default=None),
    all_people: bool = True,
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=100),
    diary_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ctx = _require_photo_search(db, user, diary_id)
    if day and (start_date or end_date):
        raise HTTPException(status_code=400, detail="당일 검색과 기간 검색은 동시에 지정할 수 없습니다.")
    if bool(start_date) != bool(end_date):
        raise HTTPException(status_code=400, detail="기간 검색은 시작일과 종료일을 모두 지정해야 합니다.")
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=400, detail="시작일이 종료일보다 늦습니다.")
    if start_date and end_date and (end_date - start_date).days > 6:
        raise HTTPException(status_code=400, detail="사진 검색 기간은 최대 7일(시작일과 종료일 포함)까지 가능합니다.")
    client = immich_scope.client(ctx)
    person_name = _diary_person_name(db, user, diary_id)
    db.commit()          # Release the DB connection while waiting for Immich
    if not person_ids and not all_people and person_name:
        people = await client.people()
        matches = [p for p in people if p.get("name") == person_name]
        if matches:
            person_ids = [matches[0]["id"]]
    result = await client.smart_search(q.strip(), day, start_date, end_date, person_ids, page, size, media="all")
    hidden = access.hidden_assets(db, user, [a.get("id") for a in result["items"]])
    return {"items": _with_media([a for a in result["items"] if a.get("id") not in hidden]), "nextPage": result["nextPage"], "page": page, "query": q.strip()}


async def repair_media_types() -> int:
    """Fix videos attached to entries that were recorded as 'photos (IMAGE)'.
    (Videos attached before the video column existed, or while Immich briefly did not answer, were saved as IMAGE,
     and once saved that record is trusted, so they do not play in the viewer)"""
    vids: dict = {}
    conns: list[int | None] = [None] if settings_store.immich_on() else []
    with Session(engine) as db:
        conns += [d for d in access.own_immich_ids(db) if immich_scope.diary_conf(d)["enabled"]]   # Diary-specific Immich too
    for c in conns:
        try:
            vids.update(await immich_scope.client(c).video_durations())
        except HTTPException:
            if c is None:
                raise
            log.warning("Could not fetch the video list of own Immich (diary %s).", c)
    if not vids:
        return 0
    fixed = 0
    with Session(engine) as db:
        ids = list(vids)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            rows = db.scalars(select(EntryPhoto).where(
                EntryPhoto.immich_asset_id.in_(chunk),
                )).all()
            for r in rows:
                right = vids.get(r.immich_asset_id)
                # Fix the type if it was recorded as a photo, or if the duration was milliseconds misread as seconds (e.g. 2662)
                wrong_len = right is not None and (r.duration is None or abs((r.duration or 0) - right) > 0.5)
                if r.media_type != "VIDEO" or wrong_len:
                    fixed += 1
                r.media_type = "VIDEO"
                if right is not None:
                    r.duration = right
        db.commit()
    return fixed


async def _repair_media_types_quietly():
    try:                                   # Even if the default Immich is off, check own-Immich diaries if any
        n = await repair_media_types()
        if n:
            log.info("Fixed video media types: %s", n)
    except Exception:
        log.warning("Skipped video type check (possibly an Immich connection problem)", exc_info=True)


@app.post("/api/admin/repair-media")
async def admin_repair_media(admin: User = Depends(access.require_admin), _=Depends(check_csrf)):
    """Run again manually (it also runs once automatically at server start)"""
    n = await repair_media_types()
    with Session(engine) as db:
        access.log_admin(db, admin.username, "동영상 종류 바로잡기", f"{n}개 바로잡음")
        db.commit()
    return {"fixed": n}


# ---------- Find photos again when their ID changes (file fingerprint) ----------
# Immich gives the same photo a new ID when an external library folder is moved, re-imported or reinstalled.
# If the original file content is unchanged, the fingerprint (checksum, SHA-1) is the same, so the stored fingerprint is used to find the new ID and relink it.
# (Jobs that only change sidecars (XMP) or the DB, such as translating place names, keep the fingerprint. Writing to the original file changes it.)
_HEAL_TRIED: dict[str, float] = {}


def _pick_same_file(cands: list[dict], file_name: str | None, old_id: str) -> dict | None:
    ok = [c for c in cands if c.get("id") and c.get("id") != old_id and not c.get("isTrashed")
          and c.get("visibility") not in ("hidden", "locked")]
    if not ok:
        return None
    same = [c for c in ok if file_name and c.get("originalFileName") == file_name]
    return (same or ok)[0]


def _remap_asset(db: Session, old: str, new: str) -> int:
    """Replace the old ID with the new one in entries, tag records and address records. If the entry already has the new ID, delete the old row."""
    n = 0
    for r in db.scalars(select(EntryPhoto).where(EntryPhoto.immich_asset_id == old)).all():
        dup = db.scalar(select(EntryPhoto.id).where(EntryPhoto.entry_id == r.entry_id, EntryPhoto.immich_asset_id == new))
        if dup:
            db.delete(r)
        else:
            r.immich_asset_id = new
        n += 1
    for r in db.scalars(select(ImmichTagPush).where(ImmichTagPush.asset_id == old)).all():
        dup = db.scalar(select(ImmichTagPush.id).where(ImmichTagPush.entry_id == r.entry_id,
                                                     ImmichTagPush.asset_id == new, ImmichTagPush.tag_key == r.tag_key))
        if dup:
            db.delete(r)
        else:
            r.asset_id = new
    db.execute(delete(PhotoPlace).where(PhotoPlace.asset_id.in_([old, new])))   # The address is fetched again next time it is viewed
    _SET_CACHE.clear()
    return n


# ---------- Admin → Diaries: Google Drive photos → the same files in Immich (after switching the photo source) ----------
# Drive fingerprints are stored in Immich's format (SHA-1, base64), so an identical file uploaded to Immich has the same value.
_D2I_JOBS: dict[int, dict] = {}


def _remap_in_diary(db: Session, diary_id: int, old: str, new: str) -> int:
    """Like _remap_asset, but only for entries of this diary (the same Drive photo may stay attached in other Drive diaries)."""
    n = 0
    ids = select(DiaryEntry.id).where(DiaryEntry.diary_id == diary_id)
    for r in db.scalars(select(EntryPhoto).where(EntryPhoto.immich_asset_id == old, EntryPhoto.entry_id.in_(ids))).all():
        dup = db.scalar(select(EntryPhoto.id).where(EntryPhoto.entry_id == r.entry_id, EntryPhoto.immich_asset_id == new))
        if dup:
            db.delete(r)
        else:
            r.immich_asset_id = new
        n += 1
    db.execute(delete(PhotoPlace).where(PhotoPlace.asset_id == new))   # The address is fetched again next time it is viewed
    _SET_CACHE.clear()
    return n


async def _d2i_job(diary_id: int, admin_name: str, st: dict) -> None:
    res = {"checked": 0, "moved": 0, "not_found": 0, "no_fingerprint": 0, "not_found_days": [], "errors": 0}
    try:
        with Session(engine) as db:
            d = db.get(Diary, diary_id)
            conn = diary_id if d.photo_source == "immich_own" else None
            rows = db.execute(select(EntryPhoto.immich_asset_id, func.max(EntryPhoto.checksum), func.max(EntryPhoto.file_name))
                              .join(DiaryEntry, DiaryEntry.id == EntryPhoto.entry_id)
                              .where(DiaryEntry.diary_id == diary_id, EntryPhoto.immich_asset_id.like(gdrive.PREFIX + "%"))
                              .group_by(EntryPhoto.immich_asset_id)).all()
        client = immich_scope.client(conn)
        st.update(phase="Immich 사진 목록 받는 중", total=len(rows))
        by_ck: dict[str, list] = {}
        for a in await client.all_fingerprints(on_page=lambda n: st.update(listed=n)):
            if a.get("checksum"):
                by_ck.setdefault(a["checksum"], []).append(a)
        st["phase"] = "바꾸는 중"
        lost: list[str] = []
        for aid, ck, fn in rows:
            res["checked"] += 1
            st["done"] = res["checked"]
            if not _is_sha1_b64(ck):
                # Old records hold only MD5: take the SHA-1 from the stored Drive list if the file is still there
                with Session(engine) as db:
                    m = db.scalars(select(DriveMedia).where(DriveMedia.file_id == gdrive.file_id(aid), DriveMedia.sha1.is_not(None))).first()
                    if m is not None and _is_sha1_b64(m.sha1):
                        ck = m.sha1
                        for p in db.scalars(select(EntryPhoto).where(EntryPhoto.immich_asset_id == aid)).all():
                            p.checksum = ck
                        db.commit()
                        res["fingerprint_filled"] = res.get("fingerprint_filled", 0) + 1
            if not _is_sha1_b64(ck):
                res["no_fingerprint"] += 1       # MD5 only and no SHA-1 available: cannot be compared with Immich
                lost.append(aid)
                continue
            cands = by_ck.get(ck)
            if not cands:
                try:
                    cands = await client.find_by_checksum(ck)      # Archived/hidden photos may be missing from the list
                except HTTPException:
                    res["errors"] += 1
                    continue
            pick = _pick_same_file(cands or [], fn, aid)
            if pick is None:
                res["not_found"] += 1
                lost.append(aid)
                continue
            with Session(engine) as db:
                _remap_in_diary(db, diary_id, aid, pick["id"])
                db.commit()
            res["moved"] += 1
        if lost:
            with Session(engine) as db:
                days = db.scalars(select(DiaryEntry.entry_date).join(EntryPhoto, EntryPhoto.entry_id == DiaryEntry.id)
                                  .where(DiaryEntry.diary_id == diary_id, EntryPhoto.immich_asset_id.in_(lost[:2000]))
                                  .distinct().order_by(DiaryEntry.entry_date)).all()
            res["not_found_days"] = [x.isoformat() for x in days][:60]
        with Session(engine) as db:
            d = db.get(Diary, diary_id)
            access.log_admin(db, admin_name, "드라이브 사진을 Immich 로 바꾸기",
                             f"{d.name if d else diary_id} · 바꿈 {res['moved']} · 못 찾음 {res['not_found']} · 지문 없음 {res['no_fingerprint']}")
            db.commit()
        st["result"] = res
    except HTTPException as exc:
        st["error"] = exc.detail
    except Exception:
        log.exception("Drive → Immich move failed (diary %s)", diary_id)
        st["error"] = "바꾸는 중 오류가 났어요."
    finally:
        st["running"] = False


@app.post("/api/admin/diaries/{diary_id}/drive-to-immich")
async def admin_drive_to_immich(diary_id: int, admin: User = Depends(access.require_admin), _=Depends(check_csrf),
                                db: Session = Depends(get_db)):
    """Replace Google Drive photos attached to this diary's entries with the same files in Immich (found by fingerprint).
    Only for diaries whose photo source is now Immich (default or own). Photos not found stay as Drive photos."""
    d = db.get(Diary, diary_id)
    if not d:
        raise HTTPException(status_code=404, detail="일기장을 찾을 수 없습니다.")
    if d.photo_source not in ("immich", "immich_own"):
        raise HTTPException(status_code=400, detail="사진 출처를 Immich 로 바꿔 저장한 뒤 실행하십시오.")
    st = _D2I_JOBS.get(diary_id)
    if st and st.get("running"):
        raise HTTPException(status_code=409, detail="이미 진행 중입니다.")
    st = {"running": True, "phase": "준비 중", "done": 0, "total": 0, "listed": 0, "result": None, "error": None}
    _D2I_JOBS[diary_id] = st
    st["_task"] = asyncio.create_task(_d2i_job(diary_id, admin.username, st))    # Keep a reference
    return {"started": True}


@app.get("/api/admin/diaries/{diary_id}/drive-to-immich")
def admin_drive_to_immich_status(diary_id: int, admin: User = Depends(access.require_admin)):
    st = _D2I_JOBS.get(diary_id)
    if not st:
        return {"running": False, "result": None}
    return {k: st[k] for k in ("running", "phase", "done", "total", "listed", "result", "error")}


async def _heal_asset(db: Session, asset_id: str) -> str | None:
    """Once, when a photo fails to load: if Immich really no longer has that ID, find the new ID by fingerprint and relink."""
    now = time.time()
    if gdrive.is_asset(asset_id):
        # Drive photos: another file with the same fingerprint in the stored Drive lists (moved to another account/folder)
        if now - _HEAL_TRIED.get(asset_id, 0) < 600:
            return None
        _HEAL_TRIED[asset_id] = now
        row = db.execute(select(EntryPhoto.checksum, EntryPhoto.file_name).where(EntryPhoto.immich_asset_id == asset_id)).first()
        if not row or not _is_sha1_b64(row[0]):
            return None
        cands = [x for x in drive_index.by_sha1(db, row[0]) if gdrive.PREFIX + x.file_id != asset_id]
        if not cands:
            return None
        pick = ([x for x in cands if x.name == row[1]] or cands)[0]
        new = gdrive.PREFIX + pick.file_id
        _remap_asset(db, asset_id, new)
        db.commit()
        log.info("Found Drive photo again by fingerprint: %s → %s", asset_id, new)
        return new
    if now - _HEAL_TRIED.get(asset_id, 0) < 600:          # Try the same photo at most once every 10 minutes
        return None
    _HEAL_TRIED[asset_id] = now
    row = db.execute(select(EntryPhoto.checksum, EntryPhoto.file_name)
                     .where(EntryPhoto.immich_asset_id == asset_id, EntryPhoto.checksum.is_not(None))).first()
    if not row:
        return None
    try:
        client = immich_scope.client(immich_scope.conn_of_asset(db, None, asset_id))   # Immich of the attached diary
        db.commit()
        if await client.try_asset(asset_id) is not None:   # The ID still exists → a different problem
            return None
        new = _pick_same_file(await client.find_by_checksum(row[0]), row[1], asset_id)
    except HTTPException:
        return None
    if not new:
        return None
    _remap_asset(db, asset_id, new["id"])
    db.commit()
    log.info("Found photo with changed ID by fingerprint: %s → %s (%s)", asset_id, new["id"], row[1] or "")
    return new["id"]


_RELINK: dict = {"running": False, "phase": "", "done": 0, "total": 0, "result": None, "error": None, "fill_only": False}
_RELINK_TASK = None


def _is_sha1_b64(ck: str | None) -> bool:
    return bool(ck) and len(ck) == 28 and ck.endswith("=")


async def _relink_drive_photos(rep: dict, fill_only: bool):
    """Google Drive photos attached to entries: store their fingerprint (SHA-1); if the file ID changed (moved to another account/folder), relink to the file with the same fingerprint.
    'Missing photos' are only judged after all Drive diary lists have been re-fetched."""
    with Session(engine) as db:
        rows = [r for r in db.execute(select(EntryPhoto.immich_asset_id, func.max(EntryPhoto.checksum), func.max(EntryPhoto.file_name))
                                      .group_by(EntryPhoto.immich_asset_id)).all() if gdrive.is_asset(r[0])]
        if not rows:
            return
        fresh = True
        if not fill_only:
            _RELINK.update(phase="구글 드라이브 목록 받는 중", done=0, total=0)
            for d in db.scalars(select(Diary).where(Diary.photo_source == "gdrive")).all():
                try:
                    await drive_index.ensure_synced(db, d)
                except HTTPException:
                    fresh = False
                    rep["errors"] += 1
        for aid, ck, fn in rows:
            rep["checked"] += 1
            fid = gdrive.file_id(aid)
            m = db.scalars(select(DriveMedia).where(DriveMedia.file_id == fid)).first()
            if m is not None:
                if m.sha1 and ck != m.sha1:
                    for p in db.scalars(select(EntryPhoto).where(EntryPhoto.immich_asset_id == aid)).all():
                        p.checksum = m.sha1
                    rep["filled" if not _is_sha1_b64(ck) else "updated"] += 1
                continue
            if fill_only or not fresh:
                continue
            if not _is_sha1_b64(ck):
                rep["no_fingerprint"] += 1
                continue
            cands = [x for x in drive_index.by_sha1(db, ck) if x.file_id != fid]
            same = [x for x in cands if fn and x.name == fn]
            pick = (same or cands)[0] if cands else None
            if pick is not None:
                _remap_asset(db, aid, gdrive.PREFIX + pick.file_id)
                rep["relinked"] += 1
            else:
                rep["lost"] += 1
                days = db.scalars(select(DiaryEntry.entry_date).join(EntryPhoto, EntryPhoto.entry_id == DiaryEntry.id)
                                  .where(EntryPhoto.immich_asset_id == aid)).all()
                rep["lost_days"].extend(d.isoformat() for d in days)
        db.commit()


async def relink_photos(fill_only: bool = False) -> dict:
    """Check every photo attached to entries.
    - Photos present in Immich: store the fingerprint if missing.
    - Missing photos (ID changed): find the new ID by fingerprint and relink. Skipped with fill_only."""
    st = _RELINK
    with Session(engine) as db:
        rows = db.execute(select(EntryPhoto.immich_asset_id, func.max(EntryPhoto.checksum), func.max(EntryPhoto.file_name))
                          .group_by(EntryPhoto.immich_asset_id)).all()
    rows = [r for r in rows if not gdrive.is_asset(r[0])]          # Google Drive photos have nothing to do with Immich
    if fill_only:
        rows = [r for r in rows if not r[1]]
    rep = {"checked": 0, "filled": 0, "updated": 0, "relinked": 0, "lost": 0, "no_fingerprint": 0, "errors": 0, "lost_days": []}
    await _relink_drive_photos(rep, fill_only)              # Google Drive photos: via the Drive list and fingerprints
    if not rows:
        rep["lost_days"] = sorted(set(rep["lost_days"]))[:30]
        return rep
    # Split default-Immich photos and own-Immich photos and check each connection separately
    with Session(engine) as db:
        own_map = access.asset_diaries(db, None, [r[0] for r in rows])
    groups: dict[int | None, list] = {}
    for r in rows:
        groups.setdefault(own_map.get(r[0]), []).append(r)

    async def one(client, grp, label):
        # 1) Fetch the whole Immich list at once (1000 at a time)
        st.update(phase=f"{label} 사진 목록 받는 중", done=0, total=0)
        lib = await client.all_fingerprints(on_page=lambda n: st.update(done=n))
        by_id = {a["id"]: a for a in lib}
        by_ck: dict[str, list[dict]] = {}
        for a in lib:
            if a.get("checksum"):
                by_ck.setdefault(a["checksum"], []).append(a)

        # 2) Check one by one only the IDs missing from the list (archived/hidden photos may be missing)
        found: dict[str, dict | None] = {r[0]: by_id[r[0]] for r in grp if r[0] in by_id}
        rest = [r[0] for r in grp if r[0] not in by_id]
        st.update(phase="목록에 없는 사진 확인 중", done=0, total=len(rest))
        sem = asyncio.Semaphore(6)

        async def look(aid):
            async with sem:
                try:
                    found[aid] = await client.try_asset(aid)
                except HTTPException:
                    rep["errors"] += 1          # Connection problem: skip this time (do not treat as missing)
                st["done"] += 1
        await asyncio.gather(*(look(a) for a in rest))

        # 3) Store fingerprints · relink
        st.update(phase="저장 중", done=0, total=len(grp))
        with Session(engine) as db:
            for aid, ck, fn in grp:
                st["done"] += 1
                if aid not in found:
                    continue
                rep["checked"] += 1
                a = found[aid]
                if a is not None:
                    # If there is no fingerprint, or the ID is unchanged but the original content (and thus the fingerprint) changed, update to the current one
                    if a.get("checksum") and a.get("checksum") != ck:
                        for p in db.scalars(select(EntryPhoto).where(EntryPhoto.immich_asset_id == aid)).all():
                            p.checksum = a.get("checksum")
                            p.file_name = (a.get("originalFileName") or "")[:255] or None
                        rep["filled" if not ck else "updated"] += 1
                    continue
                if fill_only:
                    continue
                if not ck:
                    rep["no_fingerprint"] += 1
                    continue
                new = _pick_same_file(by_ck.get(ck, []), fn, aid)
                if not new:
                    db.commit()      # Commit what has been fixed so far to release the write lock before waiting for Immich
                    try:
                        new = _pick_same_file(await client.find_by_checksum(ck), fn, aid)   # Including places missing from the list, such as the archive
                    except HTTPException:
                        rep["errors"] += 1
                        continue
                if new:
                    _remap_asset(db, aid, new["id"])
                    rep["relinked"] += 1
                else:
                    rep["lost"] += 1
                    days = db.scalars(select(DiaryEntry.entry_date).join(EntryPhoto, EntryPhoto.entry_id == DiaryEntry.id)
                                      .where(EntryPhoto.immich_asset_id == aid)).all()
                    rep["lost_days"].extend(d.isoformat() for d in days)
            db.commit()

    for conn, grp in groups.items():
        if conn is None and not settings_store.immich_on():     # If the default Immich is off, skip those photos
            continue
        if conn is not None and not immich_scope.diary_conf(conn)["enabled"]:
            continue
        await one(immich_scope.client(conn), grp, "Immich" if conn is None else f"전용 Immich(일기장 {conn})")
    rep["lost_days"] = sorted(set(rep["lost_days"]))[:30]
    return rep


async def _relink_job(fill_only: bool, admin_name: str | None):
    st = _RELINK
    try:
        r = await relink_photos(fill_only)
        st["result"] = r
        if r["filled"] or r["updated"] or r["relinked"] or r["lost"]:
            log.info("Photo fingerprint check: checked %s · stored %s · updated %s · relinked %s · not found %s",
                     r["checked"], r["filled"], r["updated"], r["relinked"], r["lost"])
        if admin_name:
            with Session(engine) as db:
                access.log_admin(db, admin_name, "사진 다시 연결",
                                 f"확인 {r['checked']} · 지문 저장 {r['filled']} · 지문 갱신 {r['updated']} · 다시 연결 {r['relinked']} · 못 찾음 {r['lost']} · 지문 없음 {r['no_fingerprint']}")
                db.commit()
    except HTTPException as exc:
        st["error"] = str(exc.detail)
        log.warning("Photo fingerprint check failed: %s", exc.detail)
    except Exception as exc:
        st["error"] = f"{type(exc).__name__}"
        log.warning("Photo fingerprint check failed", exc_info=True)
    finally:
        st["running"] = False
        st["phase"] = ""


def _start_relink(fill_only: bool, admin_name: str | None = None) -> bool:
    """Run in the background (with many photos it takes minutes, and waiting would make the proxy in between drop the request). False if already running."""
    global _RELINK_TASK
    if _RELINK["running"]:
        return False
    _RELINK.update(running=True, result=None, error=None, fill_only=fill_only, phase="시작", done=0, total=0)
    _RELINK_TASK = asyncio.create_task(_relink_job(fill_only, admin_name))
    return True


def _relink_status() -> dict:
    return {k: _RELINK[k] for k in ("running", "phase", "done", "total", "result", "error", "fill_only")}


async def _fill_fingerprints_quietly():
    if _start_relink(fill_only=True) and _RELINK_TASK is not None:
        await _RELINK_TASK


@app.post("/api/admin/relink-photos")
async def admin_relink_photos(admin: User = Depends(access.require_admin), _=Depends(check_csrf)):
    """Only starts and returns immediately. Check progress with GET."""
    started = _start_relink(fill_only=False, admin_name=admin.username)
    return {**_relink_status(), "started": started}


@app.get("/api/admin/relink-photos")
def admin_relink_status(admin: User = Depends(access.require_admin)):
    return _relink_status()


# ---------- Kidsnote backup import (Admin → Tools) ----------
# Reads a backup folder extracted on the NAS and creates one entry per folder for that day. Photos/videos are uploaded to that diary's Immich.
_KN: dict = {"running": False, "phase": "", "done": 0, "total": 0, "result": None, "error": None, "current": "", "live": None, "check_only": False}
_KN_TASK = None


def _kn_diary(db: Session, diary_id: int) -> Diary:
    d = db.get(Diary, diary_id)
    if not d:
        raise HTTPException(status_code=404, detail="일기장이 없습니다.")
    if d.photo_source not in ("immich", access.OWN_IMMICH):
        raise HTTPException(status_code=400, detail="사진 출처가 Immich 인 일기장만 고를 수 있습니다.")
    return d


@app.get("/api/admin/kidsnote/scan")
def admin_kidsnote_scan(diary_id: int | None = None, admin: User = Depends(access.require_admin), db: Session = Depends(get_db)):
    """Preview the backup folder (changes nothing). Bodies are not sent, only their beginning."""
    r = kidsnote.scan()
    done = set(db.scalars(select(DiaryEntry.import_key).where(DiaryEntry.import_key.like("kidsnote:%"))).all())
    items = [{k: it[k] for k in ("key", "kind", "label", "date", "title", "photos", "videos", "no_date", "mismatch", "no_gps")}
             | {"has_text": bool(it["text"]), "imported": ("kidsnote:" + it["key"]) in done} for it in r["items"]]
    return {"dir": r["dir"], "exists": r["exists"], "items": items,
            "total": len(items), "imported": sum(1 for x in items if x["imported"])}


@app.get("/api/admin/kidsnote/albums")
async def admin_kidsnote_albums(diary_id: int, admin: User = Depends(access.require_admin), db: Session = Depends(get_db)):
    """Album list of that diary's Immich (those visible to the API key's account)"""
    _kn_diary(db, diary_id)
    client = immich_scope.client_for_diary(db, diary_id)
    db.close()
    res = (await client.request("GET", "/albums")).json()
    shared = (await client.request("GET", "/albums", params={"shared": "true"})).json()
    seen, out = set(), []
    for a in list(res) + list(shared):
        if a.get("id") in seen:
            continue
        seen.add(a.get("id"))
        out.append({"id": a.get("id"), "name": a.get("albumName") or "(이름 없음)", "count": a.get("assetCount") or 0})
    out.sort(key=lambda x: x["name"])
    return {"items": out}


class KidsnoteIn(BaseModel):
    diary_id: int
    album_id: str | None = Field(default=None, max_length=64)
    check_only: bool = False          # Check links only (creates no entries and changes nothing in Immich)
    upload_missing: bool = False      # Upload files not found in Immich (default: do not upload and skip that folder)
    # Location to set in Immich for photos/videos without GPS (e.g. the daycare). Empty: do not set.
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)


async def _kn_upload(client: ImmichClient, md: dict, item: dict) -> tuple[str, bool]:
    """Upload one file to Immich and return its ID (the existing ID if the same file is already there)."""
    when = md["when"] + ("+09:00" if APP_TIMEZONE == "Asia/Seoul" else "")
    p = Path(md["path"])
    with open(p, "rb") as f:
        content = f.read()
    data = {"deviceAssetId": f"kidsnote-{item['key']}/{md['name']}"[:250], "deviceId": "family-diary-kidsnote",
            "fileCreatedAt": when, "fileModifiedAt": when, "filename": p.name}
    r = await client.request("POST", "/assets", data=data, files={"assetData": (p.name, content)},
                             timeout=httpx.Timeout(600.0, connect=15.0))
    j = r.json() or {}
    aid = j.get("id")
    if not aid:
        raise HTTPException(status_code=502, detail="Immich 가 사진 번호를 돌려주지 않았습니다.")
    return aid, j.get("status") != "duplicate"


async def _kidsnote_job(diary_id: int, album_id: str | None, admin_name: str, lat: float | None = None, lon: float | None = None,
                        check_only: bool = False, upload_missing: bool = False):
    """One folder = one entry for that day. Photos are linked to ones already in Immich (no upload, Immich metadata untouched).
    Folders with files not found are skipped and reported (with upload_missing, only those files are uploaded)."""
    st = _KN
    res = {"created": 0, "skipped": 0, "uploaded": 0, "album_added": 0, "album_errors": 0, "meta_errors": 0, "gps_set": 0,
           "matched": 0, "by": {}, "missing_files": 0, "unmatched": [], "check_only": check_only,
           "failed": [], "label_missing": []}
    try:
        st.update(phase="백업 폴더 읽는 중")
        scan = await asyncio.to_thread(kidsnote.scan)
        if not scan["exists"]:
            raise RuntimeError(f"백업 폴더가 없습니다: {scan['dir']}")
        with Session(engine) as db:
            d = _kn_diary(db, diary_id)
            owner_id = d.owner_id
            client = immich_scope.client_for_diary(db, diary_id)
            done = set(db.scalars(select(DiaryEntry.import_key).where(DiaryEntry.import_key.like("kidsnote:%"))).all())
        todo = [it for it in scan["items"] if ("kidsnote:" + it["key"]) not in done]
        res["skipped"] = len(scan["items"]) - len(todo)
        matcher = kidsnote.Matcher(client)
        st.update(phase="연결 확인 중" if check_only else "가져오는 중", done=0, total=len(todo), live=res)
        for it in todo:
            st["current"] = f"{it['date']} {it['title']}"
            try:
                ids, missing = [], []
                for md in it["media"]:
                    ck = await asyncio.to_thread(kidsnote.sha1_b64, md["path"])
                    md["checksum"] = ck
                    aid, how = await matcher.find(md, ck)
                    if aid:
                        ids.append((aid, md))
                        res["matched"] += 1
                        res["by"][how] = res["by"].get(how, 0) + 1
                    else:
                        missing.append(md)
                res["missing_files"] += len(missing)
                if missing and not upload_missing:
                    res.setdefault("unmatched_keys", []).append(it["key"])
                    res["unmatched"].append(f"{it['date']} {it['title']} — Immich 에 없음 {len(missing)}개 ({', '.join(m['name'] for m in missing[:4])}{' …' if len(missing) > 4 else ''})")
                    st["done"] += 1
                    continue
                if check_only:
                    st["done"] += 1
                    continue
                for md in missing:          # When uploading: set description/date/location only on newly uploaded files
                    aid, created = await _kn_upload(client, md, it)
                    ids.append((aid, md))
                    res["uploaded"] += 1
                    if not created:
                        continue
                    body = {"description": f"{it['kind_name']} · {it['date']} · {it['title']}"[:500]}
                    if not md.get("captured"):
                        body["dateTimeOriginal"] = md["when"] + ("+09:00" if APP_TIMEZONE == "Asia/Seoul" else "")
                    if lat is not None and lon is not None and md.get("gps") is None:
                        body["latitude"], body["longitude"] = lat, lon
                    try:
                        await client.request("PUT", f"/assets/{aid}", json=body)
                        if "latitude" in body:
                            res["gps_set"] += 1
                    except HTTPException:
                        res["meta_errors"] += 1
                order = {id(md): n for n, md in enumerate(it["media"])}
                ids.sort(key=lambda x: order.get(id(x[1]), 0))
                if album_id and ids:
                    try:
                        await client.request("PUT", f"/albums/{album_id}/assets", json={"ids": [a for a, _ in ids]})
                        res["album_added"] += len(ids)
                    except HTTPException:
                        res["album_errors"] += len(ids)
                checks = [md["checksum"] for _, md in ids]
                with Session(engine) as db:
                    day = date.fromisoformat(it["date"])
                    label = it["label"]
                    lab = db.scalar(select(DiaryLabel).where(DiaryLabel.diary_id == diary_id, DiaryLabel.key == label))
                    if lab is None:
                        n = db.scalar(select(func.count()).select_from(DiaryLabel).where(DiaryLabel.diary_id == diary_id, DiaryLabel.trashed.is_(False))) or 0
                        if n < MAX_LABELS:
                            db.add(DiaryLabel(diary_id=diary_id, key=label, color="#6a5acd", sort=n))
                        else:
                            label = ""
                            if it["label"] not in res["label_missing"]:
                                res["label_missing"].append(it["label"])
                    elif lab.trashed:
                        lab.trashed = False
                    no = (db.scalar(select(func.max(DiaryEntry.entry_no_in_day)).where(DiaryEntry.diary_id == diary_id, DiaryEntry.entry_date == day)) or 0) + 1
                    e = DiaryEntry(diary_id=diary_id, entry_date=day, entry_no_in_day=no, title=it["title"] or None, text=it["text"],
                                   kind="diary", created_by=owner_id, categories=label, audience="diary",
                                   import_key="kidsnote:" + it["key"], source_file=it["key"][-255:])
                    db.add(e)
                    db.flush()
                    seen = set()
                    for i, ((aid, md), ck) in enumerate(zip(ids, checks)):
                        if aid in seen:          # Only once if the same file appears twice
                            continue
                        seen.add(aid)
                        db.add(EntryPhoto(entry_id=e.id, immich_asset_id=aid, display_order=i, media_type=md["type"],
                                          checksum=ck, file_name=Path(md["path"]).name))
                    db.commit()
                res["created"] += 1
            except Exception as exc:          # Skip only this folder and continue (pressing again later resumes)
                log.warning("Kidsnote import failed %s: %r", it["key"], exc)
                detail = exc.detail if isinstance(exc, HTTPException) else type(exc).__name__
                res["failed"].append(f"{it['date']} {it['title']} ({detail})")
            st["done"] += 1
        res["checksum_error"] = matcher.checksum_error or ""
        if check_only:
            st["result"] = res
            return
        with Session(engine) as db:
            access.log_admin(db, admin_name, "키즈노트 가져오기",
                             f"일기 {res['created']}편 · 연결 {res['matched']}개 · 업로드 {res['uploaded']}개 · 건너뜀 {len(res['unmatched'])} · 실패 {len(res['failed'])}")
            db.commit()
        st["result"] = res
    except Exception as exc:
        log.exception("Kidsnote import error")
        st["error"] = exc.detail if isinstance(exc, HTTPException) else str(exc)
    finally:
        st["running"] = False
        st["phase"] = ""
        st["current"] = ""


@app.post("/api/admin/kidsnote/import")
async def admin_kidsnote_import(payload: KidsnoteIn, admin: User = Depends(access.require_admin),
                                _=Depends(check_csrf), db: Session = Depends(get_db)):
    """Only starts and returns immediately. Check progress with GET."""
    global _KN_TASK
    _kn_diary(db, payload.diary_id)
    immich_scope.client_for_diary(db, payload.diary_id)     # Report here if there is no connection
    db.close()
    if _KN["running"]:
        return {**_KN, "started": False}
    _KN.update(running=True, result=None, error=None, phase="시작", done=0, total=0, current="", live=None, check_only=payload.check_only)
    _KN_TASK = asyncio.create_task(_kidsnote_job(payload.diary_id, payload.album_id or None, admin.username,
                                                 payload.lat if payload.lon is not None else None, payload.lon if payload.lat is not None else None,
                                                 payload.check_only, payload.upload_missing))
    return {**_KN, "started": True}


@app.get("/api/admin/kidsnote/diagnose")
async def admin_kidsnote_diagnose(diary_id: int, key: str, admin: User = Depends(access.require_admin), db: Session = Depends(get_db)):
    """Why files of one folder are not found in Immich: which Immich account is searched, fingerprint search results, same-name candidates"""
    _kn_diary(db, diary_id)
    client = immich_scope.client_for_diary(db, diary_id)
    db.close()
    scan = await asyncio.to_thread(kidsnote.scan)
    it = next((x for x in scan["items"] if x["key"] == key), None)
    if not it:
        raise HTTPException(status_code=404, detail="그 폴더를 찾지 못했습니다.")
    try:
        me = (await client.request("GET", "/users/me")).json()
        who = f"{me.get('name') or ''} <{me.get('email') or ''}>"
    except HTTPException as exc:
        who = f"(이름 확인 불가: API 키에 사용자 정보 읽기 권한이 없습니다 — 찾기와는 무관)" if "403" in str(exc.detail) else f"(확인 실패: {exc.detail})"
    mt = kidsnote.Matcher(client)
    miss, ok = [], 0
    for md in it["media"]:                 # Details only for files not found (up to 6)
        ck = await asyncio.to_thread(kidsnote.sha1_b64, md["path"])
        aid, _how = await mt.find(md, ck)
        if aid:
            ok += 1
        elif len(miss) < 6:
            miss.append(await mt.explain(md, ck))
    return {"folder": key, "immich_user": who, "found": ok, "total": len(it["media"]), "files": miss}


@app.get("/api/admin/kidsnote/import")
def admin_kidsnote_status(admin: User = Depends(access.require_admin)):
    """Progress: folders done/total, current folder, entries created, photos linked and folders skipped so far"""
    out = {k: v for k, v in _KN.items() if k != "live"}
    lv = _KN.get("live") or {}
    out["so_far"] = {"created": lv.get("created", 0), "matched": lv.get("matched", 0),
                     "unmatched": len(lv.get("unmatched", [])), "failed": len(lv.get("failed", []))}
    return out


@app.get("/api/immich/video-check")
async def immich_video_check(
    day: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    user: User = Depends(access.require_core),
    db: Session = Depends(get_db),
):
    """Diagnostics: show step by step where videos drop out of the photo picker.
    /api/immich/video-check?day=2026-11-29  or  ?start_date=2026-11-24&end_date=2026-12-04 (max 31 days)"""
    if day:
        start_date = end_date = day
    if not start_date or not end_date or start_date > end_date or (end_date - start_date).days > 30:
        raise HTTPException(status_code=400, detail="day=YYYY-MM-DD 또는 start_date·end_date(최대 31일)를 주세요.")
    client = ImmichClient()
    people = await client.people()
    default_ids: list[str] = []          # (The old server-wide default person is gone: it is set per diary)

    async def raw(extra: dict, person_ids=None) -> list[dict]:
        body = client._build_date_filter_body(None, start_date, end_date, person_ids, 1, 1000)
        body.update(extra)
        payload = (await client.request("POST", "/search/metadata", json=body)).json()
        items = ((payload.get("assets") or {}).get("items") or []) if isinstance(payload, dict) else []
        return [a for a in items if isinstance(a, dict)]

    # Step 1: videos Immich returns for this API key (no person filter)
    vids = await raw({"type": "VIDEO"})
    # Step 2: those mixed into the photo picker's default search (default person, no type filter)
    with_person = await raw({}, default_ids) if default_ids else []
    # Step 3: exactly the photo picker code (default person search + video supplement)
    # (The photo picker covers at most 7 days, so this step is skipped for longer ranges)
    picker = {"items": []}
    if (end_date - start_date).days <= 6:
        picker = await immich_search(day=None, start_date=start_date, end_date=end_date, person_ids=None, all_people=False,
                                      page=1, size=100, diary_id=None, user=user, db=db)

    picker_ids = {a.get("id") for a in picker["items"]}
    hidden = access.hidden_assets(db, user, [a.get("id") for a in vids])
    rows = []
    for a in vids:
        exif = a.get("exifInfo") or {}
        secs = ImmichClient.duration_seconds(a)
        d = ImmichClient.asset_local_day(a)
        why = []
        if a.get("isTrashed"): why.append("휴지통")
        if a.get("isOffline"): why.append("오프라인")
        if a.get("visibility") in ("hidden", "locked"): why.append(f"숨김({a.get('visibility')}): 모션 포토의 동영상 부분 등")
        if secs is not None and secs > MAX_VIDEO_SECONDS: why.append(f"길이 {secs:.0f}초 > 한도 {MAX_VIDEO_SECONDS}초")
        if not d or d < start_date or d > end_date: why.append(f"찍은 날 {d} 이(가) 기간 밖")
        if a.get("id") in hidden: why.append("남의 비공개 일기에 붙어 있음")
        rows.append({
            "file": a.get("originalFileName"), "id": a.get("id"),
            "duration_raw": a.get("duration"), "duration_sec": secs,
            "localDateTime": a.get("localDateTime"), "fileCreatedAt": a.get("fileCreatedAt"),
            "exif_timeZone": exif.get("timeZone"), "day_used": d.isoformat() if d else None,
            "visibility": a.get("visibility"), "isArchived": a.get("isArchived"),
            "in_picker": a.get("id") in picker_ids, "why_not": why,
        })
    return {
        "range": [start_date.isoformat(), end_date.isoformat()],
        "default_person": "", "default_person_found": False,
        "max_video_seconds": MAX_VIDEO_SECONDS,
        "1_immich_videos": len(vids),
        "2_videos_in_default_person_search": sum(1 for a in with_person if a.get("type") == "VIDEO"),
        "2_types_in_default_person_search": {t: sum(1 for a in with_person if a.get("type") == t) for t in {a.get("type") for a in with_person}},
        "3_videos_in_picker_first_page": sum(1 for a in picker["items"] if a.get("type") == "VIDEO") if (end_date - start_date).days <= 6 else "기간이 7일을 넘어 건너뜀",
        "3_picker_first_page_total": len(picker["items"]),
        "videos": rows,
    }


def _with_media(items: list[dict]) -> list[dict]:
    """Add video flag and duration (s) to Immich items (the UI uses them to draw ▶ and the duration)."""
    out = []
    for a in items:
        kind, dur = ImmichClient.media_kind(a)
        out.append({**a, "is_video": kind == "VIDEO", "duration_sec": dur})
    return out


def _check_same_immich(db: Session, user: User, pctx: int | None, asset_ids: list[str]) -> None:
    """Do not mix photos from different Immich servers: photos attached to another diary (another Immich) cannot be attached to this diary."""
    for a, c in access.asset_conns(db, user, asset_ids, pctx).items():
        if c != pctx:
            raise HTTPException(status_code=400, detail="다른 Immich 에 있는 사진은 이 일기장에 붙일 수 없어요.")


async def _asset_kinds(db: Session, asset_ids: list[str], conn: int | None = None) -> dict[str, tuple]:
    """Per photo ID (IMAGE|VIDEO, duration, file fingerprint, file name). Use the record if it was attached to an entry before; otherwise ask Immich."""
    ids = list(dict.fromkeys(asset_ids))
    if not ids:
        return {}
    out = {}
    for a, t, d, c, fn in db.execute(
        select(EntryPhoto.immich_asset_id, EntryPhoto.media_type, EntryPhoto.duration, EntryPhoto.checksum, EntryPhoto.file_name)
        .where(EntryPhoto.immich_asset_id.in_(ids))
    ).all():
        if a not in out or (c and not out[a][2]):
            out[a] = (t or "IMAGE", d, c, fn)
    missing = [a for a in ids if a not in out or not out[a][2]]
    drive = drive_index.lookup(db, [a for a in missing if gdrive.is_asset(a)])      # Drive photos come from the stored list
    for a, m in drive.items():
        out[a] = ("VIDEO" if m.is_video else "IMAGE", m.duration, m.sha1 or m.md5, m.name or None)
    missing = [a for a in missing if not gdrive.is_asset(a)]
    if missing:
        db.commit()      # Release the DB connection while asking Immich one photo at a time
        try:
            client = immich_scope.client(conn)
        except HTTPException:
            client = None
        for a in missing:
            info = out.get(a, ("IMAGE", None, None, None))
            if client is not None:
                try:
                    asset = await client.get_asset(a)
                    info = (*ImmichClient.media_kind(asset), asset.get("checksum") or None, (asset.get("originalFileName") or "")[:255] or None)
                except HTTPException as exc:
                    if "HTTP 404" in str(exc.detail):     # Photos not in this Immich (IDs from another Immich etc.): do not attach
                        raise HTTPException(status_code=400, detail="이 일기장의 Immich 에 없는 사진이 들어 있어요.")
                    # Otherwise, allow attaching even if Immich briefly does not answer (recorded as a photo, fingerprint filled later)
                except Exception:
                    pass
            out[a] = info
    return out


def _check_photos_on(db: Session, entry: DiaryEntry, asset_ids: list[str]) -> None:
    diary = db.get(Diary, entry.diary_id) if entry.diary_id else None
    if asset_ids and diary is not None and not diary.photos_on:
        raise HTTPException(status_code=400, detail="이 일기장은 사진을 붙이지 않도록 설정되어 있습니다.")
    if diary is not None and _photo_src(diary) == "none":
        old = {p.immich_asset_id for p in entry.photos}       # Keep photos attached earlier; only block new attachments
        if set(asset_ids) - old:
            raise HTTPException(status_code=400, detail="이 일기장은 사진 없이 글만 쓰는 일기장이에요. 사진을 붙이려면 관리자에게 사진 출처 연결을 부탁하세요.")


@app.post("/api/diaries/{entry_id}/photos")
async def attach_photos(
    entry_id: int,
    payload: PhotoAttach,
    user: User = Depends(require_write),
    _=Depends(check_csrf),
    db: Session = Depends(get_db),
):
    entry = access.get_editable_entry(db, user, entry_id)
    _check_photos_on(db, entry, payload.asset_ids)
    if not all(_valid_asset(a) for a in payload.asset_ids):
        raise HTTPException(status_code=400, detail="잘못된 사진 번호가 있습니다.")
    pctx = access.photo_ctx(db, user, entry.diary_id)     # Own-Immich diary: only photos from that Immich
    if set(payload.asset_ids) - access.allowed_assets(db, user, payload.asset_ids, pctx):
        raise HTTPException(status_code=403, detail="연결할 수 없는 사진이 들어 있습니다.")
    _check_same_immich(db, user, pctx, payload.asset_ids)
    existing = {p.immich_asset_id for p in entry.photos}
    kinds = await _asset_kinds(db, [a for a in payload.asset_ids if a not in existing], pctx)
    next_order = max((p.display_order for p in entry.photos), default=-1) + 1
    for asset_id in payload.asset_ids:
        if asset_id not in existing:
            mt, dur, ck, fn = kinds.get(asset_id, ("IMAGE", None, None, None))
            db.add(EntryPhoto(entry_id=entry_id, immich_asset_id=asset_id, display_order=next_order, media_type=mt, duration=dur,
                              checksum=ck, file_name=fn))
            existing.add(asset_id)
            next_order += 1
    db.commit()
    return {"ok": True}


@app.put("/api/diaries/{entry_id}/photos")
async def replace_photos(
    entry_id: int,
    payload: PhotoAttach,
    user: User = Depends(require_write),
    _=Depends(check_csrf),
    db: Session = Depends(get_db),
):
    entry = access.get_editable_entry(db, user, entry_id)
    _check_photos_on(db, entry, payload.asset_ids)
    if not all(_valid_asset(a) for a in payload.asset_ids):
        raise HTTPException(status_code=400, detail="잘못된 사진 번호가 있습니다.")
    pctx = access.photo_ctx(db, user, entry.diary_id)     # Own-Immich diary: only photos from that Immich
    if set(payload.asset_ids) - access.allowed_assets(db, user, payload.asset_ids, pctx):
        raise HTTPException(status_code=403, detail="연결할 수 없는 사진이 들어 있습니다.")
    _check_same_immich(db, user, pctx, payload.asset_ids)
    deduped: list[str] = []
    for aid in payload.asset_ids:
        if aid not in deduped:
            deduped.append(aid)
    kinds = await _asset_kinds(db, deduped, pctx)    # Check the type before deleting
    db.query(EntryPhoto).filter(EntryPhoto.entry_id == entry_id).delete()
    for order_idx, asset_id in enumerate(deduped):
        mt, dur, ck, fn = kinds.get(asset_id, ("IMAGE", None, None, None))
        db.add(EntryPhoto(entry_id=entry_id, immich_asset_id=asset_id, display_order=order_idx, media_type=mt, duration=dur,
                          checksum=ck, file_name=fn))
    db.commit()
    return {"ok": True, "count": len(deduped)}


@app.get("/api/immich/assets/{asset_id}/video")
async def immich_video(
    asset_id: str,
    request: Request,
    d: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Video playback. Follows the same permission rules as photos and forwards Range requests to Immich so the phone can resume from the middle.
    d: the diary being viewed (for own-Immich diaries, videos not in any entry come from that Immich)."""
    if not _valid_asset(asset_id):
        raise HTTPException(status_code=400, detail="잘못된 동영상 번호입니다.")
    ctx, conn = _asset_gate(db, user, asset_id, d, "동영상")
    db.close()      # Permission check done: do not hold the DB connection while waiting for Immich/Drive (it reopens automatically when used again)
    try:
        if gdrive.is_asset(asset_id):
            client, upstream = await gdrive.media_stream(gdrive.file_id(asset_id), request.headers.get("range"))
        else:
            client, upstream = await immich_scope.client(conn).video_stream(asset_id, request.headers.get("range"))
    except HTTPException as exc:
        new = await _heal_asset(db, asset_id) if exc.status_code == 502 else None
        if not new:
            raise
        if gdrive.is_asset(new):
            client, upstream = await gdrive.media_stream(gdrive.file_id(new), request.headers.get("range"))
        else:
            client, upstream = await immich_scope.client(conn).video_stream(new, request.headers.get("range"))
    headers = {k: upstream.headers[k] for k in ("content-length", "content-range") if k in upstream.headers}
    headers["Accept-Ranges"] = upstream.headers.get("accept-ranges", "bytes")
    headers["Cache-Control"] = "private, no-store"        # Videos are not stored on the device
    headers["X-Accel-Buffering"] = "no"                   # Make the Synology reverse proxy (nginx) stream directly instead of buffering

    async def body():
        try:
            async for chunk in upstream.aiter_raw(256 * 1024):
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(body(), status_code=upstream.status_code, headers=headers,
                             media_type=upstream.headers.get("content-type", "video/mp4"))


# Photo cache: stored on the device (no-cache) but every view asks the server "may I still see this?".
# If permission is unchanged only 304 (use your copy) is returned, so the photo is not downloaded again — fast,
# and if permission was removed a 403 goes out and it disappears immediately.
THUMB_CACHE = "private, no-cache"


def _etag_match(request: Request, etag: str) -> bool:
    inm = request.headers.get("if-none-match") or ""
    return any(t.strip().removeprefix("W/") == etag for t in inm.split(","))


def _asset_gate(db: Session, user: User, asset_id: str, d: int | None, what: str = "사진"):
    """Check permission to open a photo/video → (ctx, connection to fetch from). Looked up in the per-user snapshot (access.snapshot),
    so photos attached to entries need no DB query (dozens of thumbnails at once stay fast)."""
    ctx = access.photo_ctx(db, user, d)
    linked = access._linked_sets(db, user, [asset_id])
    if asset_id not in access.allowed_assets(db, user, [asset_id], ctx, linked):
        raise HTTPException(status_code=403, detail=f"이 {what}을 볼 수 없습니다.")
    conn = None if gdrive.is_asset(asset_id) else immich_scope.conn_of_asset(db, user, asset_id, ctx, linked)
    return ctx, conn


@app.get("/api/immich/assets/{asset_id}/thumbnail")
async def immich_thumbnail(
    asset_id: str,
    request: Request,
    size: str = Query("thumbnail"),
    d: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not _valid_asset(asset_id):
        raise HTTPException(status_code=400, detail="잘못된 사진 번호입니다.")
    ctx, conn = _asset_gate(db, user, asset_id, d)          # Photos picked/searched in an own-Immich diary
    immich_size = "preview" if size == "preview" else "thumbnail"
    etag = f'"{asset_id.lower() if UUID_RE.match(asset_id) else asset_id}-{immich_size}"'
    if _etag_match(request, etag):
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": THUMB_CACHE})
    # Permission check done: do not hold the DB connection while waiting for Immich/Drive.
    # (Holding it used to fill all 15 DB connections when dozens of thumbnails loaded at once, so later requests stalled for 30 s and failed)
    db.close()
    if gdrive.is_asset(asset_id):
        try:
            data, ctype = await gdrive.thumbnail(gdrive.file_id(asset_id), immich_size == "preview")
        except HTTPException:
            new = await _heal_asset(db, asset_id)          # Drive photo moved and given a new ID: find it again by fingerprint
            if not new:
                raise
            data, ctype = await gdrive.thumbnail(gdrive.file_id(new), immich_size == "preview")
        return Response(content=data, media_type=ctype, headers={"Cache-Control": THUMB_CACHE, "ETag": etag})
    try:
        response = await immich_scope.client(conn).request("GET", f"/assets/{asset_id}/thumbnail", params={"size": immich_size})
    except HTTPException as exc:
        new = await _heal_asset(db, asset_id) if exc.status_code == 502 else None   # Photo with a changed ID: find it again by fingerprint
        if not new:
            raise
        response = await immich_scope.client(conn).request("GET", f"/assets/{new}/thumbnail", params={"size": immich_size})
    return Response(
        content=response.content,
        media_type=response.headers.get("content-type", "image/jpeg"),
        headers={"Cache-Control": THUMB_CACHE, "ETag": etag},
    )

def _tz_offset_minutes(tz_name, wall: datetime) -> int | None:
    """Convert the timezone Immich recorded (e.g. 'UTC+9', 'Asia/Seoul') into an offset in minutes. None if unknown."""
    if not tz_name:
        return None
    s = str(tz_name).strip()
    m = re.fullmatch(r"(?:UTC|GMT)\s*(?:([+-])(\d{1,2})(?::?(\d{2}))?)?", s, re.I)
    if m:
        if not m.group(1):
            return 0
        mins = int(m.group(2)) * 60 + int(m.group(3) or 0)
        return -mins if m.group(1) == "-" else mins
    try:
        off = wall.replace(tzinfo=ZoneInfo(s)).utcoffset()
        return int(off.total_seconds() // 60) if off is not None else None
    except Exception:
        return None


def _format_taken_label(asset: dict) -> str | None:
    tz = ZoneInfo(APP_TIMEZONE)
    exif = asset.get("exifInfo") or {}
    try:
        dt = ImmichClient.local_datetime(asset)          # Videos without timezone: value corrected to Korean time
        if dt is None:
            raw = exif.get("dateTimeOriginal")
            if not raw:
                return None
            dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            dt = (dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)).replace(tzinfo=None)
        wd = ["월", "화", "수", "목", "금", "토", "일"][dt.weekday()]
        ampm = "오전" if dt.hour < 12 else "오후"
        hour12 = dt.hour % 12 or 12

        # Add GMT only when not Korea (+09:00). Do not add it without timezone info.
        off = _tz_offset_minutes(exif.get("timeZone"), dt)
        gmt = ""
        if off is not None and off != 540:          # 540 minutes = Korea (+09:00)
            sign = "+" if off >= 0 else "-"
            gmt = f" GMT{sign}{abs(off) // 60:02d}:{abs(off) % 60:02d}"

        return f"{dt.year}년 {dt.month}월 {dt.day}일 ({wd}) · {ampm} {hour12}:{dt.minute:02d}{gmt}"
    except ValueError:
        return str(asset.get("localDateTime") or "")

def _calc_age_at(birth_str: str | None, ref_iso: str | None) -> int | None:
    if not birth_str:
        return None
    try:
        b_date = date.fromisoformat(str(birth_str)[:10])
        ref_date = date.fromisoformat(str(ref_iso)[:10]) if ref_iso else date.today()
        age = ref_date.year - b_date.year - ((ref_date.month, ref_date.day) < (b_date.month, b_date.day))
        return age if age >= 0 else None
    except ValueError:
        return None


@app.get("/api/immich/assets/{asset_id}/info")
async def immich_asset_info(asset_id: str, d: int | None = Query(None), user: User = Depends(get_current_user),
                            db: Session = Depends(get_db)):
    if not _valid_asset(asset_id):
        raise HTTPException(status_code=400, detail="잘못된 사진 번호입니다.")
    ctx = access.photo_ctx(db, user, d)
    if asset_id not in access.allowed_assets(db, user, [asset_id], ctx):
        raise HTTPException(status_code=403, detail="이 사진을 볼 수 없습니다.")
    if gdrive.is_asset(asset_id):                 # Drive photos: only capture time and file name from the stored list
        m = drive_index.lookup(db, [asset_id]).get(asset_id)
        label = None
        if m is not None and m.taken_at.year > 1970:
            t = m.taken_at
            label = f"{t.year}년 {t.month}월 {t.day}일 ({'월화수목금토일'[t.weekday()]})"
            if not (t.hour == 12 and t.minute == 0):       # Exactly 12:00 means a 'date-only photo' (date taken from a parenting app diary), so the time is not shown
                label += f" · {'오전' if t.hour < 12 else '오후'} {t.hour % 12 or 12}:{t.minute:02d}"
        return {"id": asset_id, "taken_at": label, "description": (m.name if m else ""), "people": [],
                "location": {"label": None, "latitude": None, "longitude": None, "camera": None}, "source": "gdrive"}
    conn = immich_scope.conn_of_asset(db, user, asset_id, ctx)
    # Location/people: based on the diary being viewed (all-diaries view: audience settings only, narrowest)
    lvl, idiary = access.photo_info_level(db, user, asset_id, access.visible_diary(db, user, d))
    db.close()      # Release the DB connection while waiting for Immich (it reopens automatically when used again below)
    try:
        asset = await immich_scope.client(conn).get_asset(asset_id)
    except HTTPException as exc:
        new = await _heal_asset(db, asset_id) if exc.status_code == 502 else None
        if not new:
            raise
        asset = await immich_scope.client(conn).get_asset(new)
    exif = asset.get("exifInfo") if isinstance(asset.get("exifInfo"), dict) else {}
    ref_date = asset.get("localDateTime") or asset.get("fileCreatedAt") or exif.get("dateTimeOriginal")

    people_out = []
    for p in (asset.get("people") or []) if lvl["people"] == "show" else []:
        if not isinstance(p, dict) or not p.get("id"):
            continue
        people_out.append({
            "id": p.get("id"),
            "name": p.get("name") or "이름 없음",
            "age": _calc_age_at(p.get("birthDate"), ref_date),
        })

    lat = exif.get("latitude")
    lon = exif.get("longitude")
    city = exif.get("city")
    state = exif.get("state")
    country = exif.get("country")
    place_parts = [x for x in (city, state, country) if x]
    precision = lvl["location"]     # Without location permission, only as precise as the audience setting (so the home location is not revealed)
    if precision != "exact":
        if precision in ("coarse", "mid"):
            nd = 2 if precision == "coarse" else 3                              # 2 decimals ≈ 1 km, 3 decimals ≈ 100 m
            lat = round(lat, nd) if isinstance(lat, (int, float)) else None
            lon = round(lon, nd) if isinstance(lon, (int, float)) else None
        elif precision == "hide":
            lat = lon = None
            place_parts = []

    return {
        "id": asset.get("id") or asset_id,
        "taken_at": _format_taken_label(asset),
        "description": asset.get("description") or exif.get("description") or "",
        "people": people_out,
        "conn": conn,                     # Own-Immich diary ID (so similar photos etc. come from the same Immich)
        "diary": idiary,                  # Reference diary for location/people (sent as d= when fetching people face images)
        "location": {
            "label": ", ".join(place_parts) if place_parts else None,
            "latitude": lat,
            "longitude": lon,
            "precision": precision,
            "camera": " ".join(x for x in (exif.get("make"), exif.get("model")) if x) or None,
        },
    }


class PhotoPlace(Base):
    """Table storing each photo's address text, asked from Immich only once (created automatically at server start if missing)."""
    __tablename__ = "photo_places"
    asset_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    label: Mapped[str | None] = mapped_column(String(300), nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


@app.post("/api/admin/clear-places")
def admin_clear_places(admin: User = Depends(access.require_admin), _=Depends(check_csrf), db: Session = Depends(get_db)):
    """Delete all stored photo addresses. Press it after renaming places in Immich (e.g. English → Korean);
    timeline card addresses are fetched from Immich again the next time they are shown."""
    n = db.execute(delete(PhotoPlace)).rowcount or 0
    _SET_CACHE.clear()                       # Also clear cached name lists used for place/people search (so old English names do not remain)
    access.log_admin(db, admin.username, "장소 이름 새로 받기", f"저장된 사진 주소 {n}개를 지움")
    db.commit()
    return {"cleared": n}


def _asset_place_label(asset: dict) -> str | None:
    """Same format as the address in the photo viewer (LB): city, state, country"""
    exif = asset.get("exifInfo") if isinstance(asset.get("exifInfo"), dict) else {}
    parts = [x for x in (exif.get("city"), exif.get("state"), exif.get("country")) if x]
    return ", ".join(parts) if parts else None


@app.get("/api/places")
async def entry_places(
    ids: str = Query(..., min_length=1, max_length=400),
    d: int | None = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Representative address per entry. If the first photo has no address, look only at the second photo (never the third).
    Each photo is asked from Immich only once and stored, so it is fast from the second time on."""
    try:
        entry_ids = [int(x) for x in ids.split(",") if x.strip()][:30]
    except ValueError:
        raise HTTPException(status_code=400, detail="일기 번호가 올바르지 않습니다.")
    if entry_ids:                      # Only entries I can see, and only if that diary shows locations
        seen = dict(db.execute(select(DiaryEntry.id, DiaryEntry.diary_id)
                               .where(DiaryEntry.id.in_(entry_ids), access.can_see_cond(user))).all())
        okd: dict = {}
        view = access.visible_diary(db, user, d)     # Based on the diary being viewed; all-diaries view uses audience settings only
        for did in set(seen.values()):
            if view is None:
                lv = access.diary_privacy(db, did) if user.role != "admin" else access.FULL_INFO
            elif did == view:
                lv = access.info_level(db, user, did)
            else:
                lv = access._info_min(access.info_level(db, user, view), access.info_level(db, user, did))
            okd[did] = lv["location"] != "hide"
        entry_ids = [i for i in entry_ids if i in seen and okd.get(seen[i])]
    first_two: dict[int, list[str]] = {}
    if entry_ids:
        rows = db.execute(
            select(EntryPhoto.entry_id, EntryPhoto.immich_asset_id)
            .where(EntryPhoto.entry_id.in_(entry_ids))
            .order_by(EntryPhoto.entry_id, EntryPhoto.display_order)
        ).all()
        for eid, aid in rows:
            lst = first_two.setdefault(eid, [])
            if len(lst) < 2:
                lst.append(aid)
    wanted = {a for lst in first_two.values() for a in lst}
    own = access.asset_diaries(db, user, list(wanted))          # Own-Immich diary photos → that diary ID
    conn_on = {c: immich_scope.on_for(db, c) for c in {own.get(a) for a in wanted}}
    cached: dict[str, str | None] = {}
    if wanted:
        cached = {p.asset_id: p.label for p in db.scalars(select(PhotoPlace).where(PhotoPlace.asset_id.in_(wanted))).all()}

    sem = asyncio.Semaphore(4)               # Ask Immich for only 4 photos at a time
    memo: dict[str, asyncio.Future] = {}
    new_rows: list[PhotoPlace] = []
    failed: set[str] = set()

    async def fetch(aid: str):
        if gdrive.is_asset(aid):                 # Drive photos have no known address (stored once as 'none')
            new_rows.append(PhotoPlace(asset_id=aid, label=None))
            return None
        conn = own.get(aid)
        if not conn_on.get(conn):                # Do not ask if Immich is off (ask again when it is turned on)
            failed.add(aid)
            return None
        async with sem:
            try:
                asset = await immich_scope.client(conn).get_asset(aid)
            except Exception:
                failed.add(aid)              # Temporary errors are not stored; ask again next time
                return None
        label = _asset_place_label(asset if isinstance(asset, dict) else {})
        new_rows.append(PhotoPlace(asset_id=aid, label=label))
        return label

    async def label_of(aid: str):
        if aid in cached:
            return cached[aid]
        if aid not in memo:
            memo[aid] = asyncio.ensure_future(fetch(aid))
        return await memo[aid]

    async def one(eid: int):
        for aid in first_two.get(eid, []):
            label = await label_of(aid)
            if label:
                return eid, label
        return eid, None

    db.close()          # Do not hold the DB connection while asking Immich for addresses (reopen when storing)
    results = await asyncio.gather(*(one(e) for e in entry_ids))
    if new_rows:
        try:
            for r in new_rows:
                db.merge(r)
            db.commit()
        except Exception:
            db.rollback()
    retry = [eid for eid, label in results if label is None and any(a in failed for a in first_two.get(eid, []))]
    return {"places": {str(eid): label for eid, label in results}, "retry": retry}

@app.post("/api/places/reset")
async def reset_places(
    user: User = Depends(get_current_user),
    _=Depends(check_csrf),
    db: Session = Depends(get_db),
):
    """Delete all stored representative addresses (including English ones). They are fetched from Immich again the next time an entry is opened."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="관리자만 사용할 수 있습니다.")
    n = db.execute(delete(PhotoPlace)).rowcount
    db.commit()
    return {"deleted": n}


@app.get("/api/immich/people/{person_id}/thumbnail")
async def immich_person_thumbnail(person_id: str, request: Request, d: int | None = Query(None),
                                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    # Face images: core family and groups with "show full photo location/people" only (person IDs are only known from photo info that person can see)
    # d: reference diary given by the photo info (must allow full location/people in that diary). From that Immich for own Immich
    vd = access.visible_diary(db, user, d)
    ctx = access.photo_ctx(db, user, d)
    if access.info_level(db, user, vd)["people"] != "show":
        raise HTTPException(status_code=403, detail="인물 사진을 볼 수 없습니다.")
    db.close()
    if not UUID_RE.match(person_id):
        raise HTTPException(status_code=400, detail="잘못된 인물 번호입니다.")
    etag = f'"p-{ctx or 0}-{person_id.lower()}"'
    if _etag_match(request, etag):
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": THUMB_CACHE})
    response = await immich_scope.client(ctx).person_thumbnail(person_id)
    return Response(
        content=response.content,
        media_type=response.headers.get("content-type", "image/jpeg"),
        headers={"Cache-Control": THUMB_CACHE, "ETag": etag},
    )

@app.get("/manifest.json")
def manifest_file():
    return FileResponse("static/manifest.json", media_type="application/manifest+json")

@app.get("/sw.js")
def service_worker_file(request: Request):
    return _cached_file(request, "static/sw.js", "application/javascript")