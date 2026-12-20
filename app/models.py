from datetime import datetime, date
from sqlalchemy import String, Integer, Float, Date, DateTime, ForeignKey, Text, UniqueConstraint, Boolean
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .database import Base

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(20), default="viewer")  # admin/editor/viewer
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    # Accounts that must change their password at next login, like the admin/admin created at first install
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # Who can see the admin change log (set per person; moved from the old per-group 'view change log')
    can_changelog: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")

class DiaryEntry(Base):
    __tablename__ = "diary_entries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_date: Mapped[date] = mapped_column(Date, index=True)
    d_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    text: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(20), default="diary", index=True)
    entry_no_in_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    import_key: Mapped[str | None] = mapped_column(String(300), unique=True, nullable=True)
    source_file: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    legacy_images_json: Mapped[str] = mapped_column(Text, default="[]")
    legacy_missing_images_json: Mapped[str] = mapped_column(Text, default="[]")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    measurements: Mapped[list["Measurement"]] = relationship(back_populates="entry", cascade="all, delete-orphan")
    photos: Mapped[list["EntryPhoto"]] = relationship(back_populates="entry", cascade="all, delete-orphan")
    categories: Mapped[str] = mapped_column(String(64), default="", server_default="")
    # Which diary the entry belongs to (the diary's audience groups become this entry's audience)
    diary_id: Mapped[int | None] = mapped_column(ForeignKey("diaries.id"), nullable=True, index=True)
    # Audience: 'diary' = follow the diary default / 'custom' = groups chosen as chips for this entry only / 'private' = only me
    # (Co-write groups and the diary owner always see it unless it is 'private')
    audience: Mapped[str] = mapped_column(String(10), default="diary", server_default="diary")

class Measurement(Base):
    __tablename__ = "measurements"
    __table_args__ = (UniqueConstraint("entry_id", "metric", name="uq_measurement_entry_metric"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("diary_entries.id", ondelete="CASCADE"), index=True)
    metric: Mapped[str] = mapped_column(String(30))
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(20))
    entry: Mapped[DiaryEntry] = relationship(back_populates="measurements")

class DiaryChip(Base):
    """Kinds of numeric records defined by the diary owner (e.g. height cm, weight kg, LDL cholesterol mg/dL).
    Each entry's values are stored in measurements with metric=key. Deleting moves it to the trash (trashed): values in existing entries stay visible."""
    __tablename__ = "diary_chips"
    __table_args__ = (UniqueConstraint("diary_id", "key", name="uq_diary_chip"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    diary_id: Mapped[int] = mapped_column(ForeignKey("diaries.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(30))          # Same value as measurements.metric (e.g. height, c3f9a1)
    name: Mapped[str] = mapped_column(String(20))
    unit: Mapped[str] = mapped_column(String(12), default="")
    sort: Mapped[int] = mapped_column(Integer, default=0)
    trashed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class EntryPhoto(Base):
    __tablename__ = "entry_photos"
    __table_args__ = (UniqueConstraint("entry_id", "immich_asset_id", name="uq_entry_asset"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("diary_entries.id", ondelete="CASCADE"), index=True)
    immich_asset_id: Mapped[str] = mapped_column(String(80), index=True)
    display_order: Mapped[int] = mapped_column(Integer, default=0)
    media_type: Mapped[str] = mapped_column(String(10), default="IMAGE", server_default="IMAGE")   # IMAGE or VIDEO
    duration: Mapped[float | None] = mapped_column(Float, nullable=True)                           # Video duration (s)
    # File fingerprint: SHA-1 (base64) computed by Immich from the original file content. Used to find the photo again when its ID changes (folder move, re-import).
    checksum: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)                      # Original file name (used to choose when several share the same fingerprint)
    entry: Mapped[DiaryEntry] = relationship(back_populates="photos")


# ---------- Diaries · groups · audience ----------

class Diary(Base):
    """A diary. Each entry belongs to one diary; members of groups linked to the diary can see its entries."""
    __tablename__ = "diaries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    # Owner: the person who can change this diary's groups, labels and settings (if none, only the admin manages it)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    # Header at the top of the screen (e.g. subtitle 'FAMILY JOURNAL', title 'Our family's record')
    subtitle: Mapped[str] = mapped_column(String(40), default="", server_default="")
    title: Mapped[str] = mapped_column(String(80), default="", server_default="")
    calendar_ids: Mapped[str] = mapped_column(Text, default="", server_default="")   # Linked Google Calendar IDs (comma separated, changed by the admin only)
    dday_base: Mapped[date | None] = mapped_column(Date, nullable=True)              # D+ base date (no D+ display if empty)
    photos_on: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")  # Attach photos/videos
    # How Google events are imported: prefix (title starts with a label) · anywhere (label anywhere in the title) · all (all events, gray without a label)
    gcal_mode: Mapped[str] = mapped_column(String(10), default="prefix", server_default="prefix")
    # Photo source: immich (default Immich) · immich_own (this diary's own Immich; URL/key stored by the admin in app_settings)
    # · gdrive (Google Drive folder) · none. Folders and own Immich are set by the admin only (so nobody can plug in someone else's)
    photo_source: Mapped[str] = mapped_column(String(10), default="immich", server_default="immich")
    drive_folder: Mapped[str] = mapped_column(String(120), default="", server_default="")
    tag_sync: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")   # Also attach entry tags to Immich photos
    # Immich person name searched first in the photo picker and auto diary (empty: all photos regardless of person)
    default_person: Mapped[str] = mapped_column(String(80), default="", server_default="")
    # Photo permissions (the admin sets limits; the owner can narrow them further)
    owner_search: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")    # Owner photo search too (admin)
    owner_loc: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")       # Owner exact location too (admin)
    owner_people: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")    # Owner people too (admin)
    # For members without location/people permission: location exact/coarse/hide · people show/hide. *_max is the admin limit; the owner value ('') means 'use the limit'
    priv_loc_max: Mapped[str] = mapped_column(String(10), default="coarse", server_default="coarse")
    priv_loc: Mapped[str] = mapped_column(String(10), default="", server_default="")
    priv_people_max: Mapped[str] = mapped_column(String(10), default="hide", server_default="hide")
    priv_people: Mapped[str] = mapped_column(String(10), default="", server_default="")


class DiaryLabel(Base):
    """Labels used per diary (e.g. Trip, Meeting). Entries store the keys joined with commas."""
    __tablename__ = "diary_labels"
    __table_args__ = (UniqueConstraint("diary_id", "key", name="uq_diary_label"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    diary_id: Mapped[int] = mapped_column(ForeignKey("diaries.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(20))
    color: Mapped[str] = mapped_column(String(9), default="#888888")
    sort: Mapped[int] = mapped_column(Integer, default=0)
    # Labels deleted by the owner go to the trash instead of disappearing (restoring shows that label on entries again)
    trashed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class EntryAudience(Base):
    """Groups that can see entries with audience='custom'. If the group is removed from the diary, it automatically loses access."""
    __tablename__ = "entry_audience"
    __table_args__ = (UniqueConstraint("entry_id", "group_id", name="uq_entry_audience"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("diary_entries.id", ondelete="CASCADE"), index=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("family_groups.id", ondelete="CASCADE"), index=True)


class FamilyGroup(Base):
    """A group (e.g. mom·dad·kid). Members of groups with is_core=True can also see photos not linked to entries and use Immich search."""
    __tablename__ = "family_groups"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)
    is_core: Mapped[bool] = mapped_column(Boolean, default=False)
    # Groups that see exact photo location and people (name/age) even outside the core family (e.g. grandparents). Off by default
    photo_info: Mapped[bool] = mapped_column(Boolean, default=False)


class GroupMember(Base):
    """Which account belongs to which group"""
    __tablename__ = "group_members"
    __table_args__ = (UniqueConstraint("group_id", "user_id", name="uq_group_member"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("family_groups.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)


class DiaryGroupLimit(Base):
    """Limits of group links the admin allowed for a diary. The diary owner can only remove within these (view / co-write);
    groups outside the limits cannot be added, and links cannot be widened beyond them (view → co-write). Actual links are in diary_groups."""
    __tablename__ = "diary_group_limits"
    __table_args__ = (UniqueConstraint("diary_id", "group_id", name="uq_diary_group_limit"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    diary_id: Mapped[int] = mapped_column(ForeignKey("diaries.id", ondelete="CASCADE"), index=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("family_groups.id", ondelete="CASCADE"), index=True)
    can_edit: Mapped[bool] = mapped_column(Boolean, default=False)
    photo_search: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    photo_loc: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    photo_people: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class DiaryGroup(Base):
    """Link between a diary and a group. With can_edit=True, the group's members co-write and edit the diary's entries; otherwise they only view."""
    __tablename__ = "diary_groups"
    __table_args__ = (UniqueConstraint("diary_id", "group_id", name="uq_diary_group"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    diary_id: Mapped[int] = mapped_column(ForeignKey("diaries.id", ondelete="CASCADE"), index=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("family_groups.id", ondelete="CASCADE"), index=True)
    can_edit: Mapped[bool] = mapped_column(Boolean, default=False)
    # Whether this group's chip is on by default when writing a new entry (= the diary's default audience). Co-write groups always see entries.
    default_on: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    # Audience icon color (#rrggbb; empty uses the UI default color)
    color: Mapped[str] = mapped_column(String(7), default="", server_default="")
    # Photo permissions (per diary). Within what the admin enabled (allowed), the owner can turn things off (…_off).
    # photo_search: Immich search for this diary — photo picker, auto diary, smart/place/similar photos, photos not in any entry
    # photo_loc   : exact photo location (otherwise per the diary audience)
    # photo_people: people in photos (name/age/face) and people search (otherwise per the diary audience)
    photo_search: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    photo_loc: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    photo_people: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    search_off: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    loc_off: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    people_off: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # (Old column from when location/people was a single column. Unused after migration)
    photo_info: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    info_off: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class AdminLog(Base):
    """Record of admin changes to accounts, groups and diaries (seen by the admin and core family)"""
    __tablename__ = "admin_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    admin_name: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(60))
    detail: Mapped[str] = mapped_column(Text, default="")


# ---------- Login records (managed by the server) ----------

class UserSession(Base):
    """One login = one row. The cookie only holds a random ID; without a row here the cookie is useless.
    Deleting rows on logout, password change or deactivation ends that device's login immediately.
    The ID itself is not stored, only its hash (so a leaked DB file cannot be used to steal logins)."""
    __tablename__ = "user_sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sid_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    user_agent: Mapped[str] = mapped_column(String(200), default="")


class LoginFailure(Base):
    """Failed password attempts. The same records are seen across restarts and multiple workers."""
    __tablename__ = "login_failures"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(160), index=True)
    at: Mapped[float] = mapped_column(Float, index=True)


class DriveMedia(Base):
    """Photo/video list of a Google Drive folder (stored to search by capture date). Per diary, refreshed periodically."""
    __tablename__ = "drive_media"
    __table_args__ = (UniqueConstraint("diary_id", "file_id", name="uq_drive_media"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    diary_id: Mapped[int] = mapped_column(ForeignKey("diaries.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[str] = mapped_column(String(120), index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    mime: Mapped[str] = mapped_column(String(80), default="")
    md5: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sha1: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)   # File fingerprint (base64 SHA-1, same as Immich)
    taken_at: Mapped[datetime] = mapped_column(DateTime)
    taken_day: Mapped[date] = mapped_column(Date, index=True)
    is_video: Mapped[bool] = mapped_column(Boolean, default=False)
    duration: Mapped[float | None] = mapped_column(Float, nullable=True)


class DriveSync(Base):
    """When each diary's Drive list was last fetched, and the result"""
    __tablename__ = "drive_sync"
    diary_id: Mapped[int] = mapped_column(ForeignKey("diaries.id", ondelete="CASCADE"), primary_key=True)
    folder_id: Mapped[str] = mapped_column(String(120), default="")
    synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(String(300), default="")


class AppSetting(Base):
    """Server settings set in the admin screen (Immich URL/key etc.). Keys are never sent back to the UI."""
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
