"""Photo permission check: explains why a person can (or cannot) use photo search, exact location and people in each diary.
Read-only; changes nothing in the DB.

  docker exec -it <container> python -m app.perm_check <username>
  docker exec -it <container> python -m app.perm_check <username> <photo id>     # as when opening that photo
"""
import sys

from sqlalchemy import select

from . import access
from .database import SessionLocal
from .models import User, Diary, DiaryGroup, FamilyGroup, GroupMember

SRC = {"immich": "default Immich", "immich_own": "own Immich", "gdrive": "Google Drive", "none": "no photos"}
LOC = {"exact": "exact (4 decimals)", "mid": "mid (3 decimals)", "coarse": "coarse (2 decimals)", "hide": "hidden"}
PPL = {"show": "shown", "hide": "hidden"}


def yn(b):
    return "O" if b else "X"


def _why(db, user, d, owner_attr, flag, off, label):
    out = []
    if d.owner_id == user.id and getattr(d, owner_attr):
        out.append("diary owner + 'owner " + label + "' on")
    rows = db.execute(
        select(FamilyGroup.name)
        .join(DiaryGroup, DiaryGroup.group_id == FamilyGroup.id)
        .join(GroupMember, GroupMember.group_id == FamilyGroup.id)
        .where(DiaryGroup.diary_id == d.id, GroupMember.user_id == user.id, flag.is_(True), off.is_(False))).all()
    out += [f"{label} of group '{n}'" for (n,) in rows]
    return ", ".join(out) or None


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    db = SessionLocal()
    try:
        user = db.scalar(select(User).where(User.username == argv[1]))
        if user is None:
            print(f"Account '{argv[1]}' not found.")
            return 1
        print(f"Account: {user.username} ({user.display_name}) · role: {user.role}")
        if user.role == "admin":
            print("→ Admin accounts always see full photo location/people. Test permissions by logging in with a regular account.")
        groups = db.scalars(select(FamilyGroup.name).join(GroupMember, GroupMember.group_id == FamilyGroup.id)
                            .where(GroupMember.user_id == user.id)).all()
        print("Groups:", ", ".join(groups) or "(none)")

        mine = set(db.scalars(access._owned_diary_ids(user)).all()) | set(db.scalars(access._my_diary_ids(user)).all())
        default_by = []
        for d in db.scalars(select(Diary).where(Diary.id.in_(mine)).order_by(Diary.id)).all():
            print()
            print(f"■ [{d.id}] {d.name} · photo source: {SRC.get(d.photo_source or 'immich', d.photo_source)}"
                  + (" · I am the owner" if d.owner_id == user.id else ""))
            for n, ce, ps, pl, pp, so, lo, po in db.execute(
                    select(FamilyGroup.name, DiaryGroup.can_edit, DiaryGroup.photo_search, DiaryGroup.photo_loc,
                           DiaryGroup.photo_people, DiaryGroup.search_off, DiaryGroup.loc_off, DiaryGroup.people_off)
                    .join(DiaryGroup, DiaryGroup.group_id == FamilyGroup.id)
                    .join(GroupMember, GroupMember.group_id == FamilyGroup.id)
                    .where(DiaryGroup.diary_id == d.id, GroupMember.user_id == user.id)).all():
                print(f"   Group '{n}': {'co-write' if ce else 'view'} · photo search {yn(ps)}{' (off by owner)' if ps and so else ''}" f" · location {yn(pl)}{' (off by owner)' if pl and lo else ''} · people {yn(pp)}{' (off by owner)' if pp and po else ''}")
            if d.owner_id == user.id:
                print(f"   Owner: photo search {yn(d.owner_search)} · location {yn(d.owner_loc)} · people {yn(d.owner_people)}")
            s = _why(db, user, d, "owner_search", DiaryGroup.photo_search, DiaryGroup.search_off, "photo search")
            wl = _why(db, user, d, "owner_loc", DiaryGroup.photo_loc, DiaryGroup.loc_off, "location")
            wp = _why(db, user, d, "owner_people", DiaryGroup.photo_people, DiaryGroup.people_off, "people")
            pv = access.diary_privacy(db, d.id)
            lv = access.info_level(db, user, d.id)
            print(f"   → photo search: {yn(s)}" + (f"  ({s})" if s else ""))
            print(f"   → location: {LOC[lv['location']]}  (" + (wl or f"no location permission → audience. admin limit {d.priv_loc_max}, owner choice {d.priv_loc or 'use limit'}") + ")")
            print(f"   → people: {PPL[lv['people']]}  (" + (wp or f"no people permission → audience. admin limit {d.priv_people_max}, owner choice {d.priv_people or 'use limit'}") + ")")
            print(f"     All-diaries view uses audience only: location {LOC[pv['location']]} · people {PPL[pv['people']]}")
            if s and (d.photo_source or "immich") == "immich":
                default_by.append(d.name)

        print()
        if default_by:
            print("All-diaries view: default Immich search allowed (default-Immich diaries with photo search: " + ", ".join(default_by) + ")")
        else:
            print("All-diaries view: default Immich search not allowed")
        print("In the all-diaries view, location/people are shown at the narrowest audience setting among diaries, regardless of group permissions.")

        if len(argv) >= 3:
            aid = argv[2].strip()
            print()
            att = access._attached_diaries(db, user, aid)
            names = {i: n for i, n in db.execute(select(Diary.id, Diary.name)).all()}
            print(f"Photo {aid}: attached (visible) diaries: " + (", ".join(names.get(i, str(i)) for i in att) or "none"))
            for v in sorted(mine):
                lv, _ = access.photo_info_level(db, user, aid, v)
                print(f"   Opened inside diary '{names.get(v)}': location {LOC[lv['location']]} · people {PPL[lv['people']]}")
            lv, _ = access.photo_info_level(db, user, aid, None)
            print(f"   Opened in the all-diaries view: location {LOC[lv['location']]} · people {PPL[lv['people']]}")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
