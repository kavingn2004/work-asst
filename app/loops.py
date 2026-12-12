"""Loops and watches (kind "item" in data/work.db): load/save, state rules, merge of a dashboard pull, owner edits."""
import argparse
import copy
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from app import db, drafts

ROOT = Path(__file__).resolve().parent.parent
LOOPS = db.DB  # the database file; every path= below means a database file

PULLED = {"title", "status", "raised", "link", "slack", "closed_on", "watch", "last_pulled", "blocked_by", "unblock_date"}  # link: the loop record; slack: its thread
OWNER = {"due", "urgent", "how_to_close", "close_msg"}
# One status rule for every source. 'escalating' is the dashboard's short state while an escalation posts.
OPEN = {"open", "in progress", "watching", "escalating"}
RANK = {"overdue": 0, "today": 1, "urgent": 2, "later": 3, "closed": 4}
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
FULL_ID = re.compile(r"(?:LOOP|DW)-\d{13}-[A-Z0-9]{4}")
TITLE = re.compile(r"^(?:(?P<code>[A-Z0-9]{4}) - )?(?P<t>.*?)(?: - (?P<urgent>urgent))?"
                   r"(?: - due (?P<due>\d{4}-\d{2}-\d{2}))?$")


def is_open(status):
    return (status or "").lower() in OPEN


def locked(path=None):
    """Hold for a whole load -> change -> save: one SQLite write transaction, so the page and the pull never overwrite each other."""
    return db.tx(path or LOOPS)


def load(path=None):
    path = path or LOOPS
    with db.reader(path):
        return {"meta": db.get_meta("loops_meta", {"version": 1, "last_pull": None}, path), "items": db.get_all("item", path)}


def save(data, path=None):
    """Writes only the items that changed (each change goes into the history table) and the meta, in one transaction."""
    path = path or LOOPS
    with db.tx(path):
        db.put_all("item", data["items"], path)
        db.put_meta("loops_meta", data["meta"], path)


def _due(item):
    return date.fromisoformat(item["due"]) if item.get("due") else None


def state(item, today):
    if item.get("closed"):
        return "closed"
    due = _due(item)
    if due is None:
        return "urgent" if item.get("urgent") else "later"
    if due < today:
        return "overdue"
    if due == today:
        return "today"
    if due == today + timedelta(days=1) or item.get("urgent"):
        return "urgent"
    return "later"


def sort_key(item, today):
    return RANK[state(item, today)], item.get("due") or "9999-12-31", item["id"]


def when_text(item, today):
    due = _due(item)
    if due is None:
        return "No due date"
    days = (due - today).days
    if days < 0:
        return f"{-days} day{'s' if days < -1 else ''} late"
    return "due today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"


def short_id(id_):
    return id_[-4:] if FULL_ID.fullmatch(id_) else id_


def _blank(id_, kind, source, now_iso):
    return {"id": id_, "kind": kind, "source": source, "title": "", "status": "open", "raised": None,
            "link": None, "slack": None, "closed_on": None, "watch": None, "blocked_by": None, "unblock_date": None, "due": None, "urgent": False, "about": "", "about_edited": False,
            "how_to_close": "", "close_msg": "", "closed": False, "closed_at": None,
            "first_seen": now_iso, "last_pulled": None}


def merge(data, pulled, now_iso):
    """Pure: returns a new dict with the pull applied (rules in the plan, Task 2)."""
    data = copy.deepcopy(data)
    items = data["items"]
    seen = set()
    for p in pulled:
        id_ = p["id"]
        seen.add(id_)
        it = items.get(id_)
        if it is None:
            it = items[id_] = _blank(id_, p.get("kind", "loop"), "dashboard", now_iso)
        if it["source"] == "manual":
            continue  # manual items are never touched
        for k in PULLED - {"last_pulled"}:
            it[k] = p.get(k)
        it["last_pulled"] = now_iso
        if not it.get("about_edited"):
            it["about"] = p.get("about") or ""
        if not is_open(p.get("status")):
            if not it["closed"] and it.get("reopened_by") != "owner":
                it["closed"], it["closed_at"] = True, now_iso
        elif it["closed"] and it.get("closed_by") != "owner":
            it["closed"], it["closed_at"] = False, None
    for id_, it in items.items():
        # only dashboard items close on absence: the pull keeps only the owner's rows
        if id_ not in seen and it["source"] == "dashboard" and not it["closed"] and it.get("reopened_by") != "owner":
            it["closed"], it["closed_at"] = True, now_iso
    return data


def _check_due(due):
    if due is not None and not (isinstance(due, str) and DATE.fullmatch(due)):
        raise ValueError(f"bad due date: {due!r}")


def _manual_id(items, now):
    id_ = "MAN-" + now.strftime("%Y%m%d%H%M%S")
    n = 2
    while id_ in items:  # two adds in the same second
        id_ = "MAN-" + now.strftime("%Y%m%d%H%M%S") + f"-{n}"
        n += 1
    return id_


def add_manual(data, title, due, urgent, about, how, close, now):
    _check_due(due)
    id_ = _manual_id(data["items"], now)
    it = _blank(id_, "loop", "manual", now.isoformat(timespec="seconds"))
    it.update(title=title, due=due, urgent=bool(urgent), about=about, how_to_close=how, close_msg=close)
    data["items"][id_] = it
    return id_


def edit_owner(data, id_, fields):
    bad = set(fields) - OWNER - {"about"}
    if bad:
        raise ValueError(f"not an owner field: {sorted(bad)}")
    _check_due(fields.get("due"))
    it = data["items"][id_]
    it.update(fields)
    if "about" in fields:
        it["about_edited"] = True


def done(data, id_, now):
    it = data["items"][id_]
    it.update(closed=True, closed_at=now.isoformat(timespec="seconds"), closed_by="owner", reopened_by=None)


def undone(data, id_):
    """Back to open. reopened_by keeps a later pull from closing it again while the dashboard still says closed."""
    it = data["items"][id_]
    it.update(closed=False, closed_at=None, closed_by=None, reopened_by="owner")


def migrate_followups(text, now=None):
    now = now or datetime.now().astimezone()
    now_iso = now.isoformat(timespec="seconds")
    lines, sections = drafts.parse(text)
    out, used = [], set()
    for title, _, body_start, end in sections:
        body = "\n".join(lines[body_start:end]).strip()
        parts = drafts.split_parts(body)
        m = TITLE.match(title)
        code = m.group("code")
        found = FULL_ID.findall(title + "\n" + body)
        match = [i for i in found if i[-4:] == code] if code else []
        id_ = (match or found or [None])[0] or code or _manual_id(used, now)
        used.add(id_)
        it = _blank(id_, "watch" if id_.startswith("DW-") else "loop", "migrated", now_iso)
        it.update(title=m.group("t"), due=m.group("due"), urgent=bool(m.group("urgent")),
                  about=parts["about"], about_edited=True, how_to_close=parts["how"], close_msg=parts["close"],
                  watch=id_ if id_.startswith("DW-") else None)
        out.append(it)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m app.loops")
    ap.add_argument("--migrate", metavar="FOLLOWUPS", required=True)
    ap.add_argument("--force", action="store_true", help="add the followups cards even if items exist")
    a = ap.parse_args(argv)
    data = load()
    if data["items"] and not a.force:
        print(f"{LOOPS} already has items; use --force to add the followups cards anyway", file=sys.stderr)
        return 1
    for it in migrate_followups(Path(a.migrate).read_text()):
        data["items"].setdefault(it["id"], it)
    save(data)
    print(f"{len(data['items'])} items in {LOOPS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
