"""The owner's own reminders (kind "reminder" in data/work.db), shown under the bell next to the clock.

A reminder: {id, text, at: "YYYY-MM-DDTHH:MM", repeat: "none" | "weekdays", done}. A weekday reminder moves to the
next weekday at the same time when marked done.
"""
import uuid
from datetime import datetime, timedelta

from app import db


def all_(path=None):
    return sorted(db.get_all("reminder", path).values(), key=lambda r: r["at"])


def add(text, at, repeat="none", path=None):
    text = (text or "").strip()
    if not text or len(text) > 300:
        raise ValueError("reminder text: 1 to 300 characters")
    datetime.strptime(at, "%Y-%m-%dT%H:%M")  # ValueError if not a date and time
    if repeat not in ("none", "weekdays"):
        raise ValueError("repeat: none or weekdays")
    r = {"id": uuid.uuid4().hex[:10], "text": text, "at": at, "repeat": repeat, "done": False}
    db.put_doc("reminder", r["id"], r, path)
    return r


def done(rid, path=None):
    with db.tx(path):
        r = db.get_doc("reminder", rid, path)[0]
        if not r:
            raise ValueError("no such reminder")
        if r["repeat"] == "weekdays":
            t = datetime.strptime(r["at"], "%Y-%m-%dT%H:%M") + timedelta(days=1)
            while t.weekday() > 4:
                t += timedelta(days=1)
            r["at"] = t.strftime("%Y-%m-%dT%H:%M")
        else:
            r["done"] = True
        db.put_doc("reminder", rid, r, path)
    return r


def delete(rid, path=None):
    with db.tx(path):
        db.put_all("reminder", {k: v for k, v in db.get_all("reminder", path).items() if k != rid}, path)
