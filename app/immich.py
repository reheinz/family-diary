import asyncio
import ipaddress
import logging
import os
import socket
import time as _time
from urllib.parse import urlsplit
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
import httpx
from fastapi import HTTPException
from .config import APP_TIMEZONE
from . import settings_store


# Maximum length (s) of videos attached to entries. Longer videos do not appear in the photo picker.
# Set the container env DIARY_MAX_VIDEO_SECONDS to change it.
MAX_VIDEO_SECONDS = int(os.environ.get("DIARY_MAX_VIDEO_SECONDS", "120"))

log = logging.getLogger("family.immich")


# All Immich requests share one connection pool (opening a connection per thumbnail is slow and floods Immich under load).
# Up to 16 requests at once; the rest wait briefly. Redirects to other addresses are not followed (so the API key cannot leak).
_SHARED: httpx.AsyncClient | None = None


def _shared_client() -> httpx.AsyncClient:
    global _SHARED
    if _SHARED is None or _SHARED.is_closed:
        _SHARED = httpx.AsyncClient(
            timeout=httpx.Timeout(45.0, connect=10.0, pool=20.0),
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=16, keepalive_expiry=30.0),
            follow_redirects=False,
        )
    return _SHARED


_PUBLIC_OK: dict[str, float] = {}       # Hosts verified in 'public' mode → time of the check (not re-checked for 5 minutes)


async def check_public_url(url: str) -> None:
    """With IMMICH_ALLOWED=public: require https and check that the host resolves only to internet (public) addresses.
    Do not connect if it resolves to private, loopback, link-local or CGNAT (100.64/10, Tailscale etc.) addresses.
    Certificates are verified too (httpx default), so swapping the name to a home address (DNS rebinding) fails on the certificate."""
    u = urlsplit(url)
    if u.scheme != "https":
        raise HTTPException(status_code=400, detail="이 서버에서는 Immich 를 https 주소로만 연결할 수 있어요.")
    host = (u.hostname or "").strip().lower()
    port = u.port or 443
    if not host or host == "localhost" or host.endswith(".local") or host.endswith(".localhost"):
        raise HTTPException(status_code=400, detail="이 서버에서는 집 안(사설) 주소의 Immich 에는 연결할 수 없어요. 인터넷에서 열리는 https 주소를 넣어 주세요.")
    key = f"{host}:{port}"
    if _time.monotonic() - _PUBLIC_OK.get(key, -1e9) < 300:
        return
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise HTTPException(status_code=502, detail="Immich 주소를 찾지 못했어요. 주소를 확인해 주세요.")
    addrs = {info[4][0].split("%")[0] for info in infos}
    try:
        bad = not addrs or any(not ipaddress.ip_address(a).is_global for a in addrs)
    except ValueError:
        bad = True
    if bad:
        log.warning("Blocked: Immich address is not public: %s → %s", host, sorted(addrs))
        raise HTTPException(status_code=400, detail="이 서버에서는 집 안(사설) 주소의 Immich 에는 연결할 수 없어요. 인터넷에서 열리는 https 주소를 넣어 주세요.")
    _PUBLIC_OK[key] = _time.monotonic()


# ---------- Connection for relaying videos (kept open and reused) ----------
_VIDEO_CLIENT: list = [None]


def _video_client() -> httpx.AsyncClient:
    c = _VIDEO_CLIENT[0]
    if c is None or c.is_closed:
        c = httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=300.0), follow_redirects=False,
                              limits=httpx.Limits(max_connections=32, max_keepalive_connections=16, keepalive_expiry=60.0))
        _VIDEO_CLIENT[0] = c
    return c


class _KeepOpen:
    """Shared connection, so do not close it (closing only the response lets the next request reuse the connection)"""
    async def aclose(self) -> None:
        return None


_KEEP = _KeepOpen()


class ImmichClient:
    def __init__(self, url: str | None = None, key: str | None = None):
        """Normally uses the connection settings from the admin screen (or env). If url/key are given, use those (for connection tests)."""
        if url is None or key is None:
            conf = settings_store.immich_conf()
            if not conf["enabled"]:
                raise HTTPException(status_code=503, detail="Immich가 연결되어 있지 않아요. 관리 → 연결에서 연결할 수 있어요.")
            url, key = conf["url"], conf["key"]
        self.base = url.rstrip("/")
        self.headers = {"x-api-key": key, "Accept": "application/json"}
        self._guard = settings_store.immich_mode() == "public"

    async def _check(self):
        if self._guard:
            await check_public_url(self.base)

    async def request(self, method: str, path: str, **kwargs):
        await self._check()
        try:
            try:
                response = await _shared_client().request(
                    method, self.base + "/api" + path, headers=self.headers, **kwargs
                )
            except (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError) as exc:
                # If a reused connection was dropped meanwhile (e.g. Immich restarted), retry a read request once on a new connection
                if method.upper() != "GET":
                    raise
                log.info("Retrying Immich connection %s %s: %r", method, path, exc)
                response = await _shared_client().request(
                    method, self.base + "/api" + path, headers=self.headers, **kwargs
                )
            response.raise_for_status()
            return response
        except httpx.HTTPStatusError as exc:
            # Details go to the server log only; the client only sees the status code
            code = exc.response.status_code
            if 300 <= code < 400:
                log.error("Immich redirected to another address (%s → %s). Please set the exact Immich address.",
                          path, exc.response.headers.get("location"))
            else:
                log.warning("Immich response error %s %s: HTTP %s %s", method, path, code, (exc.response.text or "")[:300])
            msg = ""
            if code == 400:            # For request format errors, include the reason Immich gave (for diagnostics)
                try:
                    m = exc.response.json().get("message")
                    msg = ": " + (", ".join(m) if isinstance(m, list) else str(m))[:200]
                except Exception:
                    pass
            raise HTTPException(status_code=502, detail=f"Immich 응답 오류(HTTP {code}){msg}")
        except httpx.HTTPError as exc:
            log.warning("Immich connection failed %s %s: %r", method, path, exc)
            raise HTTPException(status_code=502, detail=f"Immich 연결 실패: {type(exc).__name__}")

    async def video_stream(self, asset_id: str, range_header: str | None = None):
        """Fetch the video playback response. Forwards Range requests so the phone can resume from the middle.
        Returns (client, response); close both when done.
        During playback the phone requests many ranges, so reuse the open connection instead of reconnecting each time
        (aclose of the returned client does nothing)."""
        await self._check()
        client = _video_client()
        headers = {**self.headers, "Accept": "*/*"}
        if range_header:
            headers["Range"] = range_header
        try:
            req = client.build_request("GET", f"{self.base}/api/assets/{asset_id}/video/playback", headers=headers)
            response = await client.send(req, stream=True)
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail=f"Immich 연결 실패: {type(exc).__name__}")
        if (300 <= response.status_code < 400) or (response.status_code >= 400 and response.status_code != 416):
            log.warning("Immich video response error %s: HTTP %s", asset_id, response.status_code)
            await response.aclose()
            raise HTTPException(status_code=502, detail=f"Immich 응답 오류(HTTP {response.status_code})")
        return _KEEP, response

    @staticmethod
    def duration_seconds(asset: dict) -> float | None:
        """Convert Immich's video duration to seconds. None if unknown.
        - older Immich: h:m:s text such as '0:00:07.710000'
        - current Immich: milliseconds such as 2662 (2662 = 2.662 s)"""
        value = asset.get("duration")
        if value is None or value == "":
            return None
        try:
            text = str(value).strip()
            if ":" in text:                       # Immich's default format '0:00:07.710000' (h:m:s)
                secs = 0.0
                for part in text.split(":"):
                    secs = secs * 60 + float(part)
            else:
                secs = float(text) / 1000         # A bare number means milliseconds
        except ValueError:
            return None
        return secs if secs > 0 else None

    @classmethod
    def media_kind(cls, asset: dict) -> tuple[str, float | None]:
        if asset.get("type") == "VIDEO":
            return "VIDEO", cls.duration_seconds(asset)
        return "IMAGE", None

    async def people(self):
        response = await self.request(
            "GET", "/people", params={"page": 1, "size": 500, "withHidden": "false"}
        )
        data = response.json()
        return data.get("people", data if isinstance(data, list) else [])

    async def get_asset(self, asset_id: str) -> dict:
        response = await self.request("GET", f"/assets/{asset_id}")
        data = response.json()
        return data if isinstance(data, dict) else {}

    async def try_asset(self, asset_id: str) -> dict | None:
        """Photo info. None if Immich has no such ID (400/404). Connection problems raise as is."""
        try:
            return await self.get_asset(asset_id)
        except HTTPException as exc:
            if "HTTP 400" in str(exc.detail) or "HTTP 404" in str(exc.detail):
                return None
            raise

    async def find_by_checksum(self, checksum: str) -> list[dict]:
        """Photos with the same file fingerprint (SHA-1, base64). Finds them even if the ID changed after moving or re-importing, as long as the content is the same."""
        response = await self.request("POST", "/search/metadata", json={"checksum": checksum, "size": 20, "withDeleted": False})
        data = response.json()
        return (data.get("assets") or {}).get("items") or []

    async def person_thumbnail(self, person_id: str):
        return await self.request("GET", f"/people/{person_id}/thumbnail")

    def _build_date_filter_body(
        self,
        day: date | None,
        start_date: date | None,
        end_date: date | None,
        person_ids: list[str] | None,
        page: int,
        size: int,
    ) -> dict:
        tz = ZoneInfo(APP_TIMEZONE)
        body: dict = {"withExif": True, "size": size, "page": int(page)}
        if person_ids:
            body["personIds"] = person_ids
        if day:
            start_dt = datetime.combine(day - timedelta(days=1), time.min, tz).astimezone(timezone.utc)
            end_dt = datetime.combine(day + timedelta(days=2), time.min, tz).astimezone(timezone.utc)
            body["takenAfter"] = start_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
            body["takenBefore"] = end_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        elif start_date and end_date:
            start_dt = datetime.combine(start_date - timedelta(days=1), time.min, tz).astimezone(timezone.utc)
            end_dt = datetime.combine(end_date + timedelta(days=2), time.min, tz).astimezone(timezone.utc)
            body["takenAfter"] = start_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
            body["takenBefore"] = end_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        return body

    @classmethod
    def _filter_valid_and_date(
        cls,
        raw_items: list[dict],
        day: date | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        media: str = "image",
        stats: dict | None = None,
    ) -> list[dict]:
        out: list[dict] = []
        seen_ids: set[str] = set()
        for asset in raw_items or []:
            if not isinstance(asset, dict):
                continue
            aid = asset.get("id")
            if not aid or not isinstance(aid, str) or aid in seen_ids:
                continue
            if asset.get("isTrashed") or asset.get("isOffline"):
                continue
            # hidden = video part inside a motion photo (live photo), locked = locked folder → not shown separately
            if asset.get("visibility") in ("hidden", "locked"):
                continue
            asset_type = asset.get("type")
            if asset_type == "VIDEO":
                if media == "image":
                    continue
                dur = cls.duration_seconds(asset)
                if dur is not None and dur > MAX_VIDEO_SECONDS:      # Leave long videos out of the list
                    if stats is not None:
                        stats["long_videos"] = stats.get("long_videos", 0) + 1
                    continue
            elif asset_type and asset_type != "IMAGE":                # Exclude audio etc.
                continue
            elif media == "video":
                continue
            seen_ids.add(aid)

            if day or (start_date and end_date):
                local_day = cls.asset_local_day(asset)
                if day and local_day != day:
                    continue
                if start_date and end_date and (
                    not local_day or local_day < start_date or local_day > end_date
                ):
                    continue
            out.append(asset)
        return out

    async def search(
        self,
        day: date | None,
        start_date: date | None,
        end_date: date | None,
        person_ids: list[str] | None,
        page: int,
        size: int,
        media: str = "image",
    ):
        """Collect up to ``size`` usable images (short videos included when media='all', videos only when 'video'), following Immich's nextPage cursor."""
        cursor = int(page or 1)
        if cursor < 1:
            raise ValueError("page must be a positive integer")
        collected: list[dict] = []
        seen_ids: set[str] = set()
        seen_cursors: set[int] = set()
        next_page = None
        pages_fetched = 0
        max_pages = 20  # Safety limit for unusually large or malformed responses.
        stats: dict = {}

        while pages_fetched < max_pages:
            if cursor in seen_cursors:
                break
            seen_cursors.add(cursor)
            body = self._build_date_filter_body(day, start_date, end_date, person_ids, cursor, size)
            body["order"] = "asc"
            if media == "video":
                body["type"] = "VIDEO"
            response = await self.request("POST", "/search/metadata", json=body)
            payload = response.json()
            assets_obj = payload.get("assets") if isinstance(payload, dict) else {}
            if not isinstance(assets_obj, dict):
                assets_obj = {}
            raw_items = assets_obj.get("items") or payload.get("items") or []
            next_page = assets_obj.get("nextPage")
            pages_fetched += 1

            filtered = self._filter_valid_and_date(raw_items, day, start_date, end_date, media, stats)
            for asset in filtered:
                asset_id = asset.get("id")
                if asset_id and asset_id not in seen_ids:
                    seen_ids.add(asset_id)
                    collected.append(asset)
                    if len(collected) >= size:
                        break

            if len(collected) >= size or not next_page:
                break
            cursor = int(next_page)

        return {
            "items": collected,
            "nextPage": next_page,
            "page": int(page),
            "size": size,
            "pagesFetched": pages_fetched,
            "skippedLongVideos": stats.get("long_videos", 0),
        }

    async def video_durations(self, max_pages: int = 100) -> dict[str, float | None]:
        """IDs and durations (s) of all videos in Immich. Used to fix videos attached to entries that were recorded as 'photos'."""
        out: dict[str, float | None] = {}
        page = 1
        for _ in range(max_pages):
            body = {"size": 1000, "page": page, "type": "VIDEO", "withExif": False}
            payload = (await self.request("POST", "/search/metadata", json=body)).json()
            assets = payload.get("assets") if isinstance(payload, dict) else None
            if not isinstance(assets, dict):
                break
            for a in assets.get("items") or []:
                if isinstance(a, dict) and a.get("id") and a.get("type") == "VIDEO":
                    out[a["id"]] = self.duration_seconds(a)
            nxt = assets.get("nextPage")
            if not nxt:
                break
            try:
                page = int(nxt)
            except (TypeError, ValueError):
                break
        return out

    async def all_fingerprints(self, on_page=None, max_pages: int = 400) -> list[dict]:
        """Fetch IDs and fingerprints of all Immich photos/videos 1000 at a time (much faster than one by one).
        Archived/hidden photos may be missing, so IDs not found here are checked one at a time separately."""
        out: list[dict] = []
        page = 1
        for _ in range(max_pages):
            body = {"size": 1000, "page": page, "withExif": False}
            payload = (await self.request("POST", "/search/metadata", json=body)).json()
            assets = payload.get("assets") if isinstance(payload, dict) else None
            if not isinstance(assets, dict):
                break
            for a in assets.get("items") or []:
                if isinstance(a, dict) and a.get("id"):
                    out.append({k: a.get(k) for k in ("id", "checksum", "originalFileName", "isTrashed", "visibility")})
            if on_page:
                on_page(len(out))
            nxt = assets.get("nextPage")
            if not nxt:
                break
            try:
                page = int(nxt)
            except (TypeError, ValueError):
                break
        return out

    async def smart_search(
        self,
        query: str,
        day: date | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        person_ids: list[str] | None = None,
        page: int = 1,
        size: int = 40,
        media: str = "image",
        query_asset_id: str | None = None,
    ):
        """Search by query, or with query_asset_id find photos similar to that photo (Immich's 'similar photos')."""
        cursor = int(page or 1)
        if cursor < 1:
            raise ValueError("page must be a positive integer")
        collected: list[dict] = []
        seen_ids: set[str] = set()
        seen_cursors: set[int] = set()
        next_page = None
        pages_fetched = 0
        max_pages = 20

        while pages_fetched < max_pages:
            if cursor in seen_cursors:
                break
            seen_cursors.add(cursor)
            body = self._build_date_filter_body(day, start_date, end_date, person_ids, cursor, size)
            if query_asset_id:
                body["queryAssetId"] = query_asset_id
            else:
                body["query"] = query
            response = await self.request("POST", "/search/smart", json=body)
            payload = response.json()
            assets_obj = payload.get("assets") if isinstance(payload, dict) else {}
            if not isinstance(assets_obj, dict):
                assets_obj = {}
            raw_items = assets_obj.get("items") or payload.get("items") or []
            next_page = assets_obj.get("nextPage")
            pages_fetched += 1

            filtered = self._filter_valid_and_date(raw_items, day, start_date, end_date, media)
            for asset in filtered:
                asset_id = asset.get("id")
                if asset_id and asset_id not in seen_ids:
                    seen_ids.add(asset_id)
                    collected.append(asset)
                    if len(collected) >= size:
                        break

            if len(collected) >= size or not next_page:
                break
            cursor = int(next_page)

        return {
            "items": collected,
            "nextPage": next_page,
            "page": int(page),
            "size": size,
            "pagesFetched": pages_fetched,
        }

    @staticmethod
    def video_time_is_utc(asset: dict) -> bool:
        """Whether this is a video without timezone info.
        Videos such as mp4 often record capture time in UTC only (especially Android); without timezone info
        Immich's localDateTime is the raw UTC time, 9 hours earlier than Korean time → morning videos land on the previous day."""
        if asset.get("type") != "VIDEO":
            return False
        exif = asset.get("exifInfo") if isinstance(asset.get("exifInfo"), dict) else None
        if exif is None:
            return False                          # Do not judge if the response has no exif
        return not exif.get("timeZone") and bool(asset.get("fileCreatedAt"))

    @classmethod
    def local_datetime(cls, asset: dict) -> datetime | None:
        """Capture time (local, naive datetime)"""
        tz = ZoneInfo(APP_TIMEZONE)
        if cls.video_time_is_utc(asset):
            try:
                return datetime.fromisoformat(asset["fileCreatedAt"].replace("Z", "+00:00")).astimezone(tz).replace(tzinfo=None)
            except ValueError:
                pass
        value = asset.get("localDateTime")
        if value:
            try:
                # Immich's localDateTime is already local time, so use it as is without conversion
                return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
            except ValueError:
                pass
        value = asset.get("fileCreatedAt")
        if value:
            try:
                dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                return (dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)).replace(tzinfo=None)
            except ValueError:
                pass
        return None

    @classmethod
    def asset_local_day(cls, asset):
        dt = cls.local_datetime(asset)
        return dt.date() if dt else None