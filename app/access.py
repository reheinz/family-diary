"""Access rules for entries and photos. Deny by default; allow only explicitly permitted cases.

- Visible entries: entries I wrote, or
    · among entries that are not 'only me' (private):
      - entries in diaries I own or where my group is a 'co-write' group
      - entries following the diary default (diary): my group is linked to that diary as 'default audience'
      - entries with chosen groups (custom): I belong to a chosen group, and that group is still linked to the diary
- Editable entries: visible, and written by me or in a diary I own / co-write (editor accounts only)
  (anyone who can edit an entry can also change its audience chips)
- Delete / move to another diary: author only
- Diary settings (groups, labels, calendars, ...): diary owner (admin too)
- Admin accounts never read or write entries (they only manage accounts, groups and diaries)
- Photo permissions are per diary (the admin sets limits, the owner can only narrow them):
  · Photo search: Immich search, photo picking, auto diary and photos not in any entry for that diary (full location/people too)
  · Location/people: exact location and people of photos
  · Other members: the diary's audience settings (location exact/coarse/hidden, people shown/hidden)
  · All-diaries view and default-Immich photos not in any entry: if the user has photo search in at least one default-Immich diary
  · Diary-specific Immich (photo_source='immich_own'): only that diary's permissions apply (other diaries do not matter)
"""
import os
from datetime import datetime

from fastapi import Depends, HTTPException
from sqlalchemy import select, func, or_, and_, false
from sqlalchemy.orm import Session

from .database import get_db
from .models import User, DiaryEntry, EntryPhoto, FamilyGroup, GroupMember, DiaryGroup, AdminLog, Diary, DiaryLabel, EntryAudience, DriveMedia
from .security import get_current_user


def ensure_schema(engine) -> None:
    """create_all creates new tables but cannot add columns to existing ones, so add them here once."""
    with engine.begin() as conn:
        lcols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(diary_labels)")}
        if lcols and "trashed" not in lcols:
            conn.exec_driver_sql("ALTER TABLE diary_labels ADD COLUMN trashed BOOLEAN NOT NULL DEFAULT 0")
        cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(diary_entries)")}
        if "diary_id" not in cols:
            conn.exec_driver_sql("ALTER TABLE diary_entries ADD COLUMN diary_id INTEGER REFERENCES diaries(id)")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_diary_entries_diary_id ON diary_entries (diary_id)")
        fgcols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(family_groups)")}
        if fgcols and "photo_info" not in fgcols:   # Show full photo location/people (per group, off by default)
            conn.exec_driver_sql("ALTER TABLE family_groups ADD COLUMN photo_info BOOLEAN NOT NULL DEFAULT 0")
        gcols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(diary_groups)")}
        if gcols and "color" not in gcols:      # Color of the audience group icon
            conn.exec_driver_sql("ALTER TABLE diary_groups ADD COLUMN color VARCHAR(7) NOT NULL DEFAULT ''")
        ucols0 = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(users)")}
        if ucols0 and "must_change_password" not in ucols0:   # Force password change on first login
            conn.exec_driver_sql("ALTER TABLE users ADD COLUMN must_change_password BOOLEAN NOT NULL DEFAULT 0")
        mcols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(drive_media)")}
        if mcols and "sha1" not in mcols:      # Drive photo fingerprint (to find it again after moving to another account or to Immich)
            conn.exec_driver_sql("ALTER TABLE drive_media ADD COLUMN sha1 VARCHAR(64)")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_drive_media_sha1 ON drive_media (sha1)")
        ucols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(user_settings)")}
        if ucols and "cal_view" not in ucols:   # Default calendar tab view (calendar/list)
            conn.exec_driver_sql("ALTER TABLE user_settings ADD COLUMN cal_view VARCHAR(10) NOT NULL DEFAULT 'cal'")
        if ucols and "lang" not in ucols:        # UI language ('' = browser language)
            conn.exec_driver_sql("ALTER TABLE user_settings ADD COLUMN lang VARCHAR(5) NOT NULL DEFAULT ''")
        pcols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(entry_photos)")}
        if "checksum" not in pcols:          # File fingerprint (to find the photo again even if its Immich ID changes)
            conn.exec_driver_sql("ALTER TABLE entry_photos ADD COLUMN checksum VARCHAR(64)")
            conn.exec_driver_sql("ALTER TABLE entry_photos ADD COLUMN file_name VARCHAR(255)")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_entry_photos_checksum ON entry_photos (checksum)")
        if "media_type" not in pcols:        # Video support: all existing photos are IMAGE
            conn.exec_driver_sql("ALTER TABLE entry_photos ADD COLUMN media_type VARCHAR(10) NOT NULL DEFAULT 'IMAGE'")
        if "duration" not in pcols:
            conn.exec_driver_sql("ALTER TABLE entry_photos ADD COLUMN duration FLOAT")
        if "audience" not in cols:           # Per-entry audience: all existing entries use the 'diary default'
            conn.exec_driver_sql("ALTER TABLE diary_entries ADD COLUMN audience VARCHAR(10) NOT NULL DEFAULT 'diary'")
        gcols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(diary_groups)")}
        if "default_on" not in gcols:        # All existing links become 'default audience' (so everything looks the same as before)
            conn.exec_driver_sql("ALTER TABLE diary_groups ADD COLUMN default_on BOOLEAN NOT NULL DEFAULT 1")
        if gcols and "info_off" not in gcols:
            _migrate_photo_perms(conn, gcols)
        gcols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(diary_groups)")}
        if gcols and "photo_people" not in gcols:
            _migrate_loc_people(conn, gcols)
        ucols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(users)")}
        if ucols and "can_changelog" not in ucols:     # Move the old per-group 'view change log' flag to each member (once)
            conn.exec_driver_sql("ALTER TABLE users ADD COLUMN can_changelog BOOLEAN NOT NULL DEFAULT 0")
            conn.exec_driver_sql("UPDATE users SET can_changelog = 1 WHERE id IN (SELECT gm.user_id FROM group_members gm "
                                 "JOIN family_groups g ON g.id = gm.group_id WHERE g.is_core = 1)")
        # Chips: create height/weight/head chips for diaries that already have those records (once, only if missing)
        conn.exec_driver_sql(
            "INSERT INTO diary_chips (diary_id, key, name, unit, sort, trashed) "
            "SELECT DISTINCT e.diary_id, m.metric, "
            "CASE m.metric WHEN 'height' THEN '키' WHEN 'weight' THEN '몸무게' WHEN 'head' THEN '머리둘레' ELSE m.metric END, "
            "MAX(m.unit), CASE m.metric WHEN 'height' THEN 0 WHEN 'weight' THEN 1 WHEN 'head' THEN 2 ELSE 3 END, 0 "
            "FROM measurements m JOIN diary_entries e ON e.id = m.entry_id "
            "WHERE e.diary_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM diary_chips c WHERE c.diary_id = e.diary_id AND c.key = m.metric) "
            "GROUP BY e.diary_id, m.metric")
        # Admin-allowed group link limits: links without a limit get their current state as the limit (owners can only remove/restore within it)
        conn.exec_driver_sql(
            "INSERT INTO diary_group_limits (diary_id, group_id, can_edit, photo_search, photo_loc, photo_people) "
            "SELECT diary_id, group_id, can_edit, photo_search, photo_loc, photo_people FROM diary_groups dg "
            "WHERE NOT EXISTS (SELECT 1 FROM diary_group_limits l WHERE l.diary_id = dg.diary_id AND l.group_id = dg.group_id)")
        dcols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(diaries)")}
        if "default_person" not in dcols:     # Default person: per diary (set in the admin screen)
            conn.exec_driver_sql("ALTER TABLE diaries ADD COLUMN default_person VARCHAR(80) NOT NULL DEFAULT ''")
        if "title" not in dcols:              # Header: starts with the text that used to be hard-coded on screen
            conn.exec_driver_sql("ALTER TABLE diaries ADD COLUMN subtitle VARCHAR(40) NOT NULL DEFAULT ''")
            conn.exec_driver_sql("ALTER TABLE diaries ADD COLUMN title VARCHAR(80) NOT NULL DEFAULT ''")
            conn.exec_driver_sql("UPDATE diaries SET subtitle = 'FAMILY JOURNAL', title = '우리 가족의 기록'")
        if "owner_id" not in dcols:
            conn.exec_driver_sql("ALTER TABLE diaries ADD COLUMN owner_id INTEGER REFERENCES users(id)")
        if "calendar_ids" not in dcols:
            conn.exec_driver_sql("ALTER TABLE diaries ADD COLUMN calendar_ids TEXT NOT NULL DEFAULT ''")
        if "photo_source" not in dcols:   # Photo source (Immich / Google Drive folder)
            conn.exec_driver_sql("ALTER TABLE diaries ADD COLUMN photo_source VARCHAR(10) NOT NULL DEFAULT 'immich'")
            conn.exec_driver_sql("ALTER TABLE diaries ADD COLUMN drive_folder VARCHAR(120) NOT NULL DEFAULT ''")
        if "gcal_mode" not in dcols:      # How Google events are imported ('starts with label' is the default, as before)
            conn.exec_driver_sql("ALTER TABLE diaries ADD COLUMN gcal_mode VARCHAR(10) NOT NULL DEFAULT 'prefix'")
        if "photos_on" not in dcols:
            conn.exec_driver_sql("ALTER TABLE diaries ADD COLUMN photos_on BOOLEAN NOT NULL DEFAULT 1")
        if "tag_sync" not in dcols:
            conn.exec_driver_sql("ALTER TABLE diaries ADD COLUMN tag_sync BOOLEAN NOT NULL DEFAULT 1")
        if "dday_base" not in dcols:
            # Upgrade from a version without per-diary D+: add the column (owners set the base date in diary settings)
            # and give existing diaries the 4 default labels once
            conn.exec_driver_sql("ALTER TABLE diaries ADD COLUMN dday_base DATE")
            for (did,) in conn.exec_driver_sql("SELECT id FROM diaries").fetchall():
                for i, (key, color) in enumerate(DEFAULT_LABELS):
                    conn.exec_driver_sql(
                        "INSERT OR IGNORE INTO diary_labels (diary_id, key, color, sort) VALUES (?, ?, ?, ?)",
                        (did, key, color, i))


def _migrate_photo_perms(conn, gcols) -> None:
    """Move photo permissions to per-diary settings (once). Keep the visible scope identical right after the upgrade:
    - diaries linked to the core family group → 'photo search' on that link
    - groups with 'show full photo location/people' → 'location/people' on that link
    - if the owner is core family (or the diary uses its own Immich) → 'owner photo search'
    - Admin → Connections 'photo info visibility' → audience limit for all diaries"""
    if "photo_search" not in gcols:
        conn.exec_driver_sql("ALTER TABLE diary_groups ADD COLUMN photo_search BOOLEAN NOT NULL DEFAULT 0")
    for c in ("photo_info", "search_off", "info_off"):
        if c not in gcols:
            conn.exec_driver_sql(f"ALTER TABLE diary_groups ADD COLUMN {c} BOOLEAN NOT NULL DEFAULT 0")
    dcols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(diaries)")}
    for c, ddl in (("owner_search", "BOOLEAN NOT NULL DEFAULT 0"), ("priv_loc_max", "VARCHAR(10) NOT NULL DEFAULT 'coarse'"),
                   ("priv_loc", "VARCHAR(10) NOT NULL DEFAULT ''"), ("priv_people_max", "VARCHAR(10) NOT NULL DEFAULT 'hide'"),
                   ("priv_people", "VARCHAR(10) NOT NULL DEFAULT ''")):
        if c not in dcols:
            conn.exec_driver_sql(f"ALTER TABLE diaries ADD COLUMN {c} {ddl}")
    fg = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(family_groups)")}
    # (Own-Immich diaries never depended on the core family, so leave them as they are)
    conn.exec_driver_sql("UPDATE diary_groups SET photo_search = 1 WHERE group_id IN (SELECT id FROM family_groups WHERE is_core = 1) "
                         "AND diary_id IN (SELECT id FROM diaries WHERE photo_source != 'immich_own')")
    if "photo_info" in fg:
        conn.exec_driver_sql("UPDATE diary_groups SET photo_info = 1 WHERE group_id IN (SELECT id FROM family_groups WHERE photo_info = 1)")
    conn.exec_driver_sql(
        "UPDATE diaries SET owner_search = 1 WHERE photo_source = 'immich_own' OR owner_id IN ("
        "SELECT gm.user_id FROM group_members gm JOIN family_groups g ON g.id = gm.group_id WHERE g.is_core = 1)")
    try:
        vals = dict(conn.exec_driver_sql("SELECT key, value FROM app_settings WHERE key IN ('privacy_location', 'privacy_people')").fetchall())
    except Exception:
        vals = {}
    loc = vals.get("privacy_location") if vals.get("privacy_location") in PRIV_LOC else "coarse"
    ppl = vals.get("privacy_people") if vals.get("privacy_people") in PRIV_PEOPLE else "hide"
    conn.exec_driver_sql("UPDATE diaries SET priv_loc_max = ?, priv_people_max = ?", (loc, ppl))


def _migrate_loc_people(conn, gcols) -> None:
    """Split the single 'location/people' column into 'location' and 'people', and separate it from photo search (once).
    Keep the visible scope identical right after the upgrade: links that used to see exact location/people (photo search or location/people)
    get both on; ones the admin allowed but the owner turned off stay off. If the owner has photo search, the owner also gets location/people."""
    for c in ("photo_loc", "photo_people", "loc_off", "people_off"):
        if c not in gcols:
            conn.exec_driver_sql(f"ALTER TABLE diary_groups ADD COLUMN {c} BOOLEAN NOT NULL DEFAULT 0")
    conn.exec_driver_sql("UPDATE diary_groups SET photo_loc = 1, photo_people = 1 WHERE photo_search = 1 OR photo_info = 1")
    conn.exec_driver_sql(
        "UPDATE diary_groups SET loc_off = 1, people_off = 1 WHERE (photo_search = 1 OR photo_info = 1) "
        "AND NOT ((photo_search = 1 AND search_off = 0) OR (photo_info = 1 AND info_off = 0))")
    dcols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(diaries)")}
    for c in ("owner_loc", "owner_people"):
        if c not in dcols:
            conn.exec_driver_sql(f"ALTER TABLE diaries ADD COLUMN {c} BOOLEAN NOT NULL DEFAULT 0")
    conn.exec_driver_sql("UPDATE diaries SET owner_loc = owner_search, owner_people = owner_search")


DEFAULT_LABELS = [("Trip", "#3f8f7b"), ("Show", "#8a63b8"), ("Meet", "#d98a3d"), ("BD", "#cf5b7e")]


# ---------- Entries ----------
# All conditions below are evaluated against one DiaryEntry row of the outer query (made explicit with correlate,
# so a subquery can never run on its own and end up "allow everything").

def _my_group_ids(user: User):
    return select(GroupMember.group_id).where(GroupMember.user_id == user.id)


def _my_diary_ids(user: User, edit_only: bool = False):
    """Diaries my groups are linked to (with edit_only, only 'co-write' links)"""
    q = select(DiaryGroup.diary_id).where(DiaryGroup.group_id.in_(_my_group_ids(user)))
    if edit_only:
        q = q.where(DiaryGroup.can_edit.is_(True))
    return q


def _owned_diary_ids(user: User):
    return select(Diary.id).where(Diary.owner_id == user.id)


def _in_writer_diary(user: User):
    """DiaryEntry condition: entries in diaries I own or co-write"""
    return or_(DiaryEntry.diary_id.in_(_my_diary_ids(user, edit_only=True)),
               DiaryEntry.diary_id.in_(_owned_diary_ids(user)))


def can_see_cond(user: User):
    """DiaryEntry condition: entries this user can see"""
    if user.role == "admin":
        return false()
    mine = _my_group_ids(user)
    writer = _in_writer_diary(user)
    default_view = DiaryEntry.diary_id.in_(
        select(DiaryGroup.diary_id).where(DiaryGroup.group_id.in_(mine), DiaryGroup.default_on.is_(True)))
    custom_view = (
        select(EntryAudience.id)
        .join(DiaryGroup, DiaryGroup.group_id == EntryAudience.group_id)
        .where(EntryAudience.entry_id == DiaryEntry.id,
               DiaryGroup.diary_id == DiaryEntry.diary_id,       # The group must still be linked to this diary
               EntryAudience.group_id.in_(mine))
        .correlate(DiaryEntry)
        .exists()
    )
    return or_(
        DiaryEntry.created_by == user.id,
        and_(
            DiaryEntry.audience != "private",
            or_(
                writer,
                and_(DiaryEntry.audience == "diary", default_view),
                and_(DiaryEntry.audience == "custom", custom_view),
            ),
        ),
    )


def can_edit_cond(user: User):
    """DiaryEntry condition: entries this user can edit (entries you cannot see cannot be edited either)"""
    if user.role != "editor":
        return false()
    return and_(
        can_see_cond(user),
        or_(DiaryEntry.created_by == user.id, _in_writer_diary(user)),
    )


def get_visible_entry(db: Session, user: User, entry_id: int) -> DiaryEntry:
    entry = db.scalar(select(DiaryEntry).where(DiaryEntry.id == entry_id, can_see_cond(user)))
    if not entry:
        raise HTTPException(status_code=404, detail="일기를 찾을 수 없습니다.")
    return entry


def get_editable_entry(db: Session, user: User, entry_id: int) -> DiaryEntry:
    entry = get_visible_entry(db, user, entry_id)
    ok = db.scalar(select(func.count()).select_from(DiaryEntry).where(DiaryEntry.id == entry_id, can_edit_cond(user)))
    if not ok:
        raise HTTPException(status_code=403, detail="이 일기는 고칠 수 없습니다.")
    return entry


def writable_diary_ids(db: Session, user: User) -> list[int]:
    """Diary IDs where this user can write new entries (ascending)"""
    if user.role != "editor":
        return []
    ids = set(db.scalars(_my_diary_ids(user, edit_only=True)).all()) | set(db.scalars(_owned_diary_ids(user)).all())
    return sorted(ids)


def default_diary_id(db: Session, user: User) -> int | None:
    ids = writable_diary_ids(db, user)
    return ids[0] if ids else None


def check_writable_diary(db: Session, user: User, diary_id: int) -> None:
    if diary_id not in writable_diary_ids(db, user):
        raise HTTPException(status_code=403, detail="이 일기장에는 일기를 쓸 수 없습니다.")


# ---------- Photo permissions (per diary) ----------
# The admin sets limits per diary (per group 'photo search' and 'location/people', owner photo search, audience limit);
# the diary owner can only narrow them (turn off per group, lower the audience). The owner can never open what the admin did not allow.
PRIV_LOC = ("hide", "coarse", "mid", "exact")   # Narrow → wide (coarse 2 decimals ≈ 1 km, mid 3 decimals ≈ 100 m, exact 4 decimals ≈ 10 m)
PRIV_PEOPLE = ("hide", "show")
OWN_IMMICH = "immich_own"


def is_core_member(db: Session, user: User) -> bool:
    """Who can see the admin change log (per-user setting)."""
    return user.role != "admin" and bool(user.can_changelog)


def is_own_immich(db: Session, diary_id: int | None) -> bool:
    if diary_id is None:
        return False
    return db.scalar(select(Diary.photo_source).where(Diary.id == diary_id)) == OWN_IMMICH


def own_immich_ids(db: Session) -> set[int]:
    return set(db.scalars(select(Diary.id).where(Diary.photo_source == OWN_IMMICH)).all())


def _member_link(db: Session, user: User, diary_id: int, flag, off) -> bool:
    return bool(db.scalar(
        select(func.count()).select_from(DiaryGroup)
        .join(GroupMember, GroupMember.group_id == DiaryGroup.group_id)
        .where(DiaryGroup.diary_id == diary_id, GroupMember.user_id == user.id, flag.is_(True), off.is_(False))
    ))


def _owner_flag(db: Session, user: User, diary_id: int, attr: str) -> bool:
    d = db.get(Diary, diary_id)
    return bool(d is not None and d.owner_id == user.id and getattr(d, attr))


def _search_in(db: Session, user: User, diary_id: int) -> bool:
    if db.get(Diary, diary_id) is None:
        return False
    return _owner_flag(db, user, diary_id, "owner_search") or \
        _member_link(db, user, diary_id, DiaryGroup.photo_search, DiaryGroup.search_off)


def _loc_in(db: Session, user: User, diary_id: int) -> bool:
    return _owner_flag(db, user, diary_id, "owner_loc") or \
        _member_link(db, user, diary_id, DiaryGroup.photo_loc, DiaryGroup.loc_off)


def _people_in(db: Session, user: User, diary_id: int) -> bool:
    return _owner_flag(db, user, diary_id, "owner_people") or \
        _member_link(db, user, diary_id, DiaryGroup.photo_people, DiaryGroup.people_off)


def search_default(db: Session, user: User) -> bool:
    """Whether the user can search the whole default Immich (all-diaries view, default-Immich photos not in any entry):
    if they have photo search in at least one diary using the default Immich (it is the same library)."""
    if user.role == "admin":
        return False
    ids = db.scalars(select(Diary.id).where(Diary.photo_source == "immich")).all()
    return any(_search_in(db, user, i) for i in ids)


def visible_diary(db: Session, user: User, diary_id: int | None) -> int | None:
    """The diary ID sent by the client if this user can see it (owner or linked group), otherwise None."""
    if diary_id is None or user.role == "admin":
        return None
    sn = snapshot(user)
    return diary_id if diary_id in sn.diaries else None


def can_photo_search(db: Session, user: User, diary_id: int | None) -> bool:
    """Immich search (photo picking, auto diary, smart, people, places, similar photos) and viewing photos not in any entry.
    With diary_id, that diary's permission; without it, permission for the whole default Immich (search_default)."""
    if user.role == "admin":
        return False
    sn = snapshot(user)
    key = diary_id if diary_id is not None else "default"
    if key not in sn.search:                    # Evaluate only once per generation (while permissions have not changed)
        sn.search[key] = search_default(db, user) if diary_id is None else _search_in(db, user, diary_id)
    return sn.search[key]


def photo_ctx(db: Session, user: User, diary_id: int | None) -> int | None:
    """The diary ID sent by the client if it is an own-Immich diary this user can see, otherwise None (default Immich)."""
    d = visible_diary(db, user, diary_id)
    return d if (d is not None and d in snapshot(user).own_ids) else None


def asset_diaries(db: Session, user: User | None, ids: list[str]) -> dict[str, int]:
    """Photos attached to entries → the own-Immich diary ID to fetch them from (photos in default-Immich diaries are left out).
    With user, only entries that person can see are considered."""
    ids = [a for a in ids if a and not a.startswith("gd_")]
    if not ids:
        return {}
    if user is not None and user.role != "admin":          # Only visible entries: from the access snapshot
        oc = snapshot(user).own_conn
        return {a: oc[a] for a in ids if a in oc}
    q = (select(EntryPhoto.immich_asset_id, DiaryEntry.diary_id)
         .join(DiaryEntry, DiaryEntry.id == EntryPhoto.entry_id)
         .join(Diary, Diary.id == DiaryEntry.diary_id)
         .where(EntryPhoto.immich_asset_id.in_(ids), Diary.photo_source == OWN_IMMICH))
    if user is not None:
        q = q.where(can_see_cond(user))
    return {a: d for a, d in db.execute(q).all()}


def asset_conns(db: Session, user: User, ids: list[str], ctx: int | None = None, linked=None) -> dict[str, int | None]:
    """Connection to fetch each photo from: if attached to a visible entry, that diary (ID for own Immich, otherwise None);
    if not attached (visibly) anywhere, ctx."""
    ids = [a for a in ids if a and not a.startswith("gd_")]
    if not ids:
        return {}
    _, visible = linked if linked is not None else _linked_sets(db, user, ids)
    own = asset_diaries(db, user, ids) if visible else {}
    return {a: (own.get(a) if a in visible else ctx) for a in ids}


FULL_INFO = {"location": "exact", "people": "show"}
NO_INFO = {"location": "hide", "people": "hide"}


def _info_min(a: dict, b: dict) -> dict:
    return {"location": PRIV_LOC[min(PRIV_LOC.index(a["location"]), PRIV_LOC.index(b["location"]))],
            "people": PRIV_PEOPLE[min(PRIV_PEOPLE.index(a["people"]), PRIV_PEOPLE.index(b["people"]))]}


def info_level(db: Session, user: User, diary_id: int | None) -> dict:
    """How much photo location/people this person sees in this diary.
    Location: exact if the group (or owner) has the 'location' permission, otherwise the diary audience setting. People works the same way, separately.
    Independent of the photo search permission."""
    if user.role == "admin":
        return dict(FULL_INFO)
    if diary_id is None:
        return dict(NO_INFO)
    pv = diary_privacy(db, diary_id)
    return {"location": "exact" if _loc_in(db, user, diary_id) else pv["location"],
            "people": "show" if _people_in(db, user, diary_id) else pv["people"]}


def _attached_diaries(db: Session, user: User, asset_id: str) -> list[int]:
    """Diaries of the visible entries this photo is attached to"""
    return [d for d in dict.fromkeys(db.scalars(
        select(DiaryEntry.diary_id).join(EntryPhoto, EntryPhoto.entry_id == DiaryEntry.id)
        .where(EntryPhoto.immich_asset_id == asset_id, can_see_cond(user))).all()) if d is not None]


def photo_info_level(db: Session, user: User, asset_id: str, view: int | None) -> tuple[dict, int | None]:
    """How much location/people to show for one photo → (level, reference diary).
    - Viewing inside a diary (view): based on that diary. If the photo is not in this diary's entries but only in other diaries' entries,
      take the narrowest compared with those diaries (so what another diary blocks is not opened here).
    - All-diaries view (no view): ignore group permissions, use audience settings only, narrowest.
      Narrowest among attached diaries; if not attached, narrowest among default-Immich diaries with photo search."""
    if user.role == "admin":
        return dict(FULL_INFO), view
    attached = _attached_diaries(db, user, asset_id)
    if view is not None:
        lvl = info_level(db, user, view)
        if view not in attached:
            for d in attached:
                lvl = _info_min(lvl, info_level(db, user, d))
        return lvl, view
    cands = attached or [d for d in db.scalars(select(Diary.id).where(Diary.photo_source == "immich")).all()
                         if _search_in(db, user, d)]
    if not cands:
        return dict(NO_INFO), None
    lvl = dict(FULL_INFO)
    for d in cands:
        lvl = _info_min(lvl, diary_privacy(db, d))
    return lvl, cands[0]


def _narrow(levels: tuple, mx: str, mine: str, default: str) -> str:
    mx = mx if mx in levels else default
    if mine in levels and levels.index(mine) < levels.index(mx):
        return mine
    return mx


def diary_privacy(db: Session, diary_id: int | None) -> dict:
    """Level shown to members without location/people permission (the owner's choice within the admin limit)."""
    d = db.get(Diary, diary_id) if diary_id is not None else None
    if d is None:
        return {"location": "hide", "people": "hide"}
    return {"location": _narrow(PRIV_LOC, d.priv_loc_max, d.priv_loc, "coarse"),
            "people": _narrow(PRIV_PEOPLE, d.priv_people_max, d.priv_people, "hide")}


def require_core(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
    """Permission to search the whole default Immich (for diagnostics etc.)."""
    if not search_default(db, user):
        raise HTTPException(status_code=403, detail="이 기능을 쓸 수 있는 권한이 없습니다.")
    return user


# ---------- Per-user access snapshot (permission checks without DB queries) ----------
# Thumbnails and search results ask "can this person see it?" for every single photo ID.
# Instead of running a query joining entries, groups and audience each time, build one snapshot per user and look up sets.
# - visible : photo IDs attached to entries this person can see
# - own_conn: of those, photos in own-Immich diaries → that diary ID
# - linked  : photo IDs attached to any entry (shared by all users)
# - diaries : diaries this person can see (owner or linked group), own_ids: own-Immich diaries
# When entries, photos, audience, groups, diaries or permissions are committed, the generation number goes up and snapshots are rebuilt.
# (Other writes such as session keep-alive do not drop snapshots.) Snapshots are built with a fresh DB session, so values right after a commit are reflected.
import threading as _threading
from sqlalchemy import event as _event, inspect as _inspect
from sqlalchemy.orm import Session as _OrmSession

_ACL_VER = [0]
_ACL_LOCK = _threading.Lock()
_SNAP: dict = {}            # user_id → (generation, snapshot)
_LINKED: list = [None]      # (generation, all attached photo IDs)
_TRACK = {                  # Drop permission snapshots when a row is created or deleted, or when this column changes
    "DiaryEntry": ("diary_id", "audience", "created_by", "kind"),
    "EntryPhoto": ("immich_asset_id", "entry_id"),
    "EntryAudience": ("group_id", "entry_id"),
    "DiaryGroup": ("can_edit", "default_on", "photo_search", "photo_loc", "photo_people", "search_off", "loc_off", "people_off", "group_id"),
    "DiaryGroupLimit": ("can_edit", "photo_search", "photo_loc", "photo_people"),
    "GroupMember": ("group_id", "user_id"),
    "FamilyGroup": ("is_core",),
    "Diary": ("owner_id", "photo_source", "drive_folder", "owner_search", "owner_loc", "owner_people",
              "priv_loc_max", "priv_loc", "priv_people_max", "priv_people"),
    "User": ("role", "is_active"),
    "DriveMedia": ("diary_id", "file_id"),
}


def acl_bump() -> None:
    with _ACL_LOCK:
        _ACL_VER[0] += 1
        _SNAP.clear()
        _LINKED[0] = None


@_event.listens_for(_OrmSession, "after_flush")
def _acl_after_flush(session, _ctx) -> None:
    if session.info.get("acl_dirty"):
        return
    for obj in list(session.new) + list(session.deleted):
        if type(obj).__name__ in _TRACK:
            session.info["acl_dirty"] = True
            return
    for obj in session.dirty:
        cols = _TRACK.get(type(obj).__name__)
        if cols:
            st = _inspect(obj)
            if any(st.attrs[c].history.has_changes() for c in cols if c in st.attrs):
                session.info["acl_dirty"] = True
                return


@_event.listens_for(_OrmSession, "do_orm_execute")
def _acl_bulk(state) -> None:
    if state.is_update or state.is_delete or getattr(state, "is_insert", False):
        state.session.info["acl_dirty"] = True      # Bulk update/delete (delete(...)): drop generously


@_event.listens_for(_OrmSession, "after_commit")
def _acl_after_commit(session) -> None:
    if session.info.pop("acl_dirty", False):
        acl_bump()


@_event.listens_for(_OrmSession, "after_rollback")
def _acl_after_rollback(session) -> None:
    session.info.pop("acl_dirty", None)


class _Snap:
    __slots__ = ("visible", "own_conn", "diaries", "own_ids", "search", "ver")


def _linked_all() -> set:
    ver = _ACL_VER[0]
    hit = _LINKED[0]
    if hit and hit[0] == ver:
        return hit[1]
    from .database import SessionLocal
    with SessionLocal() as s:
        allset = set(s.scalars(select(EntryPhoto.immich_asset_id).distinct()).all())
    if _ACL_VER[0] == ver:
        _LINKED[0] = (ver, allset)
    return allset


def snapshot(user: User) -> "_Snap | None":
    """Access snapshot for this user (None for admins: they do not read entries)."""
    if user.role == "admin":
        return None
    ver = _ACL_VER[0]
    hit = _SNAP.get(user.id)
    if hit and hit[0] == ver:
        return hit[1]
    from .database import SessionLocal
    sn = _Snap()
    with SessionLocal() as s:
        rows = s.execute(
            select(EntryPhoto.immich_asset_id, DiaryEntry.diary_id, Diary.photo_source)
            .join(DiaryEntry, DiaryEntry.id == EntryPhoto.entry_id)
            .outerjoin(Diary, Diary.id == DiaryEntry.diary_id)
            .where(can_see_cond(user))).all()
        sn.visible = {a for a, _d, _p in rows}
        sn.own_conn = {a: d for a, d, p in rows if p == OWN_IMMICH}
        sn.diaries = set(s.scalars(_owned_diary_ids(user)).all()) | set(s.scalars(_my_diary_ids(user)).all())
        sn.own_ids = set(s.scalars(select(Diary.id).where(Diary.photo_source == OWN_IMMICH)).all())
    sn.search = {}
    sn.ver = ver
    if _ACL_VER[0] == ver:
        _SNAP[user.id] = (ver, sn)
    return sn


def _linked_sets(db: Session, user: User, ids: list[str]):
    """(of ids, those attached to any entry; of those, the ones attached to entries this person can see) — from the snapshot (no DB query)"""
    sn = snapshot(user)
    allset = _linked_all()
    linked_any = {a for a in ids if a in allset}
    linked_visible = {a for a in linked_any if sn and a in sn.visible}
    return linked_any, linked_visible


def allowed_assets(db: Session, user: User, asset_ids, ctx: int | None = None, linked=None) -> set[str]:
    """Photo IDs this user can see: photos attached to visible entries + (with search permission) photos not attached to any entry.
    ctx: own-Immich diary ID (checked via photo_ctx). If set, unattached photos are judged by that diary's search permission."""
    ids = list({a for a in asset_ids if a})
    if not ids:
        return set()
    linked_any, linked_visible = linked if linked is not None else _linked_sets(db, user, ids)
    allowed = set(linked_visible)
    # Google Drive photos not attached to an entry: only for co-writers of a diary using that folder (even core family cannot see another's folder)
    drive_free = [a for a in ids if a.startswith("gd_") and a not in linked_any]
    if drive_free:
        mine = writable_diary_ids(db, user)
        if mine:
            ok = set(db.scalars(select(DriveMedia.file_id).where(
                DriveMedia.file_id.in_([a[3:] for a in drive_free]), DriveMedia.diary_id.in_(mine))).all())
            allowed |= {a for a in drive_free if a[3:] in ok}
    ids = [a for a in ids if not a.startswith("gd_")]     # The 'core family' rule below applies to Immich photos only
    free = set(ids) - linked_any
    if free and can_photo_search(db, user, ctx):      # Check search permission only if there are photos not attached to an entry (timeline thumbnails are almost all attached)
        allowed |= free
    return allowed


def hidden_assets(db: Session, user: User, asset_ids) -> set[str]:
    """Photos attached to entries, but not to any entry I can see (hidden from search results)"""
    ids = list({a for a in asset_ids if a})
    if not ids:
        return set()
    linked_any, linked_visible = _linked_sets(db, user, ids)
    return linked_any - linked_visible


# ---------- Diary settings ----------

def is_diary_owner(db: Session, user: User, diary_id: int) -> bool:
    return bool(db.scalar(select(func.count()).select_from(Diary).where(Diary.id == diary_id, Diary.owner_id == user.id)))


def diary_label_keys(db: Session, diary_id: int | None, trashed: bool = False) -> list[str]:
    """Label names of the diary (trashed=True: those in the trash)"""
    if diary_id is None:
        return []
    return list(db.scalars(select(DiaryLabel.key).where(DiaryLabel.diary_id == diary_id, DiaryLabel.trashed.is_(trashed))
                           .order_by(DiaryLabel.sort, DiaryLabel.id)).all())


def view_group_ids(db: Session, diary_id: int) -> set[int]:
    """Groups selectable as chips (groups linked to this diary as 'view'; co-write groups always see entries, so they need no chip)"""
    return set(db.scalars(select(DiaryGroup.group_id).where(DiaryGroup.diary_id == diary_id, DiaryGroup.can_edit.is_(False))).all())


def set_entry_audience(db: Session, entry: DiaryEntry, mode: str, group_ids: list[int] | None) -> None:
    """Set the audience. Reject group IDs outside the selectable groups."""
    if mode not in ("diary", "custom", "private"):
        raise HTTPException(status_code=400, detail="공개 범위가 올바르지 않습니다.")
    if mode == "private" and entry.created_by is None:
        # 'Only me' = author only. Setting 'only me' on an entry without an author (e.g. imported BabyTime records) would hide it from everyone
        raise HTTPException(status_code=400, detail="작성자가 없는 일기는 '나만 보기'로 할 수 없습니다.")
    gids: set[int] = set()
    if mode == "custom":
        if entry.diary_id is None:
            raise HTTPException(status_code=400, detail="일기장이 없는 일기는 공개 그룹을 고를 수 없습니다.")
        gids = set(group_ids or [])
        if gids - view_group_ids(db, entry.diary_id):
            raise HTTPException(status_code=400, detail="이 일기장에 연결되지 않은 그룹이 들어 있습니다.")
    db.query(EntryAudience).filter(EntryAudience.entry_id == entry.id).delete()
    entry.audience = mode
    for gid in sorted(gids):
        db.add(EntryAudience(entry_id=entry.id, group_id=gid))


def entry_audience_out(db: Session, entry: DiaryEntry) -> dict:
    gids = sorted(db.scalars(select(EntryAudience.group_id).where(EntryAudience.entry_id == entry.id)).all()) if entry.audience == "custom" else []
    return {"mode": entry.audience or "diary", "group_ids": gids}


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="어드민만 쓸 수 있는 기능입니다.")
    return user


# ---------- Admin change log ----------

def log_admin(db: Session, admin_name: str, action: str, detail: str = "") -> None:
    db.add(AdminLog(at=datetime.utcnow(), admin_name=admin_name, action=action, detail=detail))
