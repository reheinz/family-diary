import hashlib
import ipaddress
import os
import secrets
import time
from datetime import datetime, timedelta

from fastapi import Request, HTTPException, Depends
from sqlalchemy import select, delete, func
from sqlalchemy.orm import Session
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from .database import get_db
from .models import User, UserSession, LoginFailure

password_hash = PasswordHasher()

def hash_password(password: str) -> str:
    return password_hash.hash(password)

def verify_password(password: str, hashed: str) -> bool:
    try:
        return password_hash.verify(hashed, password)
    except (VerificationError, InvalidHashError):
        return False

# Dummy hash so logging in with an unknown username takes as long as a real password check
# (so "existing usernames" cannot be discovered from response timing)
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))

def csrf_token() -> str:
    return secrets.token_urlsafe(32)


# ---------- Real client address ----------
# Behind a reverse proxy (Synology etc.) every request appears to come from the proxy.
# If TRUSTED_PROXIES lists the proxy addresses, X-Forwarded-For is trusted only for requests from those addresses.
# e.g. TRUSTED_PROXIES=127.0.0.1,172.16.0.0/12
def _parse_nets(text: str):
    nets = []
    for part in (text or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            pass
    return nets

TRUSTED_PROXIES = _parse_nets(os.environ.get("TRUSTED_PROXIES", ""))

def _ip(text: str):
    try:
        return ipaddress.ip_address(text.strip())
    except ValueError:
        return None

def _trusted(addr) -> bool:
    return addr is not None and any(addr in n for n in TRUSTED_PROXIES)

def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else ""
    if not _trusted(_ip(peer)):
        return peer or "?"                       # Ignore the header on requests not coming from a proxy (prevents address spoofing)
    chain = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    for raw in reversed(chain):                 # From the right (closest) side, the first address that is not a trusted proxy is the real client
        addr = _ip(raw)
        if addr is None:
            return peer                          # Do not trust the header if it contains odd values
        if not _trusted(addr):
            return str(addr)
    if chain:
        return chain[0]
    real = _ip(request.headers.get("x-real-ip", ""))
    return str(real) if real else peer


# ---------- Failed attempt limits ----------
# Per username+address pair: 3 free attempts, then 5 s → 10 s → 20 s … up to 15 minutes of waiting before retrying.
# (Someone else failing elsewhere does not block my device. Requires the real client address to work properly)
# Per address: 30 failures in 15 minutes locks for 15 minutes (prevents guessing across many usernames)
# Per username: 50 failures in 1 hour locks for 1 hour (prevents distributed guessing. From one place, the waits allow only about 10 per 15 minutes)
PAIR_WINDOW = 15 * 60
PAIR_FREE = 3
PAIR_MAX_WAIT = 15 * 60
IP_WINDOW, IP_MAX = 15 * 60, 30
USER_WINDOW, USER_MAX = 60 * 60, 50
KEEP_SECONDS = 24 * 60 * 60

def _too_many(left: float) -> HTTPException:
    secs = max(1, int(left + 0.999))
    text = f"{secs}초" if secs < 60 else f"{(secs + 59) // 60}분"
    return HTTPException(status_code=429, detail=f"시도가 너무 많습니다. {text} 뒤에 다시 해 주세요.")

def _recent(db: Session, key: str, window: float, now: float) -> list[float]:
    return list(db.scalars(
        select(LoginFailure.at).where(LoginFailure.key == key, LoginFailure.at > now - window).order_by(LoginFailure.at)
    ).all())

def throttle_check(db: Session, pair_key: str, ip_key: str | None = None, user_key: str | None = None) -> None:
    """Call before checking the password. 429 if the user must wait."""
    now = time.time()
    ts = _recent(db, pair_key, PAIR_WINDOW, now)
    if len(ts) >= PAIR_FREE:
        wait = min(5 * 2 ** (len(ts) - PAIR_FREE), PAIR_MAX_WAIT)
        left = ts[-1] + wait - now
        if left > 0:
            raise _too_many(left)
    for key, window, limit in ((ip_key, IP_WINDOW, IP_MAX), (user_key, USER_WINDOW, USER_MAX)):
        if not key:
            continue
        ts = _recent(db, key, window, now)
        if len(ts) >= limit:
            raise _too_many(ts[len(ts) - limit] + window - now)

def throttle_record(db: Session, keys: list[str | None]) -> None:
    now = time.time()
    db.execute(delete(LoginFailure).where(LoginFailure.at < now - KEEP_SECONDS))
    for k in keys:
        if k:
            db.add(LoginFailure(key=k[:160], at=now))
    db.commit()

def throttle_clear(db: Session, key: str) -> None:
    db.execute(delete(LoginFailure).where(LoginFailure.key == key))
    db.commit()


# ---------- Login records (managed by the server) ----------
SESSION_DAYS = 14
TOUCH_EVERY = timedelta(minutes=5)
# Admin accounts: the server ends the login after 5 minutes of inactivity ('Extend' in the UI refreshes the server record).
# Even with continuous use, log in again 12 hours after login.
ADMIN_IDLE = timedelta(minutes=5)
ADMIN_SESSION_HOURS = 12
ADMIN_TOUCH_EVERY = timedelta(seconds=15)
NO_TOUCH_PATHS = {"/api/auth/session"}       # Requests that only ask for the remaining time do not count as 'activity'
ADMIN_IDLE_MSG = "관리자 계정은 5분 동안 사용하지 않으면 자동으로 로그아웃됩니다. 다시 로그인해 주세요."

def _sid_hash(sid: str) -> str:
    return hashlib.sha256(sid.encode()).hexdigest()

def start_session(request: Request, db: Session, user: User) -> None:
    """Login success: create a new ID, put it in the cookie and record it on the server."""
    request.session.clear()
    sid = secrets.token_urlsafe(32)
    now = datetime.utcnow()
    db.add(UserSession(
        sid_hash=_sid_hash(sid), user_id=user.id, created_at=now, last_seen_at=now,
        expires_at=now + (timedelta(hours=ADMIN_SESSION_HOURS) if user.role == "admin" else timedelta(days=SESSION_DAYS)),
        user_agent=(request.headers.get("user-agent") or "")[:200],
    ))
    db.commit()
    request.session["sid"] = sid

def end_session(request: Request, db: Session) -> None:
    """Log out this device only"""
    sid = request.session.get("sid")
    if isinstance(sid, str):
        db.execute(delete(UserSession).where(UserSession.sid_hash == _sid_hash(sid)))
        db.commit()
    request.session.clear()

def end_all_sessions(db: Session, user_id: int) -> int:
    """Log out all devices of that person (on password change / deactivation). The caller commits."""
    return db.execute(delete(UserSession).where(UserSession.user_id == user_id)).rowcount or 0

def count_sessions(db: Session, user_id: int) -> int:
    return db.scalar(select(func.count()).select_from(UserSession).where(
        UserSession.user_id == user_id, UserSession.expires_at > datetime.utcnow())) or 0

def prune_sessions(db: Session) -> None:
    db.execute(delete(UserSession).where(UserSession.expires_at <= datetime.utcnow()))
    db.execute(delete(LoginFailure).where(LoginFailure.at < time.time() - KEEP_SECONDS))
    db.commit()

def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    sid = request.session.get("sid")
    if not isinstance(sid, str) or not sid:
        request.session.clear()                  # Old-style cookies (holding only user_id) are also ended here → log in again once
        raise HTTPException(status_code=401, detail="로그인이 필요합니다.")
    row = db.scalar(select(UserSession).where(UserSession.sid_hash == _sid_hash(sid)))
    now = datetime.utcnow()
    if not row or row.expires_at <= now:
        if row:
            db.delete(row)
            db.commit()
        request.session.clear()
        raise HTTPException(status_code=401, detail="로그인이 만료되었습니다. 다시 로그인해 주세요.")
    user = db.get(User, row.user_id)
    if not user or not user.is_active:
        db.delete(row)
        db.commit()
        request.session.clear()
        raise HTTPException(status_code=401, detail="사용자 계정을 확인할 수 없습니다.")
    if user.role == "admin":
        if now - row.last_seen_at > ADMIN_IDLE:
            db.delete(row)
            db.commit()
            request.session.clear()
            raise HTTPException(status_code=401, detail=ADMIN_IDLE_MSG)
        if request.url.path not in NO_TOUCH_PATHS and (now - row.last_seen_at > ADMIN_TOUCH_EVERY
                                                         or request.url.path == "/api/auth/extend"):
            row.last_seen_at = now
            db.commit()
    elif now - row.last_seen_at > TOUCH_EVERY:
        row.last_seen_at = now
        db.commit()
    request.state.session_seen = row.last_seen_at
    # Accounts that must change their password (e.g. the initially installed admin/admin) cannot use other features until they do
    if getattr(user, "must_change_password", False) and request.url.path not in PW_CHANGE_ALLOWED:
        raise HTTPException(status_code=403, detail="먼저 비밀번호를 바꿔 주세요.")
    return user


PW_CHANGE_ALLOWED = {"/api/auth/me", "/api/auth/logout", "/api/auth/change-password", "/api/auth/csrf", "/api/settings"}

def require_write(user: User = Depends(get_current_user)) -> User:
    # Admins only manage accounts, groups and diaries; they never write entries
    if user.role != "editor":
        raise HTTPException(status_code=403, detail="일기 작성 권한이 없습니다.")
    return user

def check_csrf(request: Request):
    cookie_token = request.cookies.get("family_csrf")
    header_token = request.headers.get("X-CSRF-Token")
    if not cookie_token or not header_token or not secrets.compare_digest(cookie_token, header_token):
        raise HTTPException(status_code=403, detail="요청 확인에 실패했습니다. 화면을 새로고침해 주세요.")
