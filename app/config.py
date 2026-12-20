"""Server settings (Docker env). Defaults are provided so the server starts even when they are empty.

- SESSION_SECRET  : if empty, /app/data/.session_secret is generated and used automatically (secret_file.py).
- Immich URL/key, Google key, calendars and default person are set in the admin screen, not in env.
  (env only sets the allowed Immich scope via IMMICH_ALLOWED: settings_store.py)
"""
import os

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./data/family_diary.db")    # Same default as before (relative to working dir /app)
SESSION_SECRET = os.environ.get("SESSION_SECRET", "")          # The real value comes from secret_file.session_secret()
SESSION_HTTPS_ONLY = os.environ.get("SESSION_HTTPS_ONLY", "false").strip().lower() in ("1", "true", "yes", "on")
DATABASE_URL = DATABASE_URL.strip() or "sqlite:///./data/family_diary.db"   # Even if compose passes an empty ${VAR}


def _timezone() -> str:
    """APP_TIMEZONE (e.g. Asia/Seoul, Europe/London). Falls back to Asia/Seoul if empty or invalid (so the server does not stop)."""
    v = os.environ.get("APP_TIMEZONE", "").strip() or "Asia/Seoul"
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(v)
        return v
    except Exception:
        import logging
        logging.getLogger("family.app").error("Unknown APP_TIMEZONE '%s'. Using Asia/Seoul.", v)
        return "Asia/Seoul"


APP_TIMEZONE = _timezone()

