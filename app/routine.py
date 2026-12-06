"""Kavin's daily routine checklist: which items are done today (meta "routine_done": {date: {item: time done}}).

The list itself lives in the page (web/src/Bell.tsx ROUTINE); this only keeps the ticks, per day, last 60 days.
"""
import re
from datetime import date, datetime

from app import db

KEY = re.compile(r"[a-z0-9-]{2,40}")


def done_on(day=None, path=None):
    return db.get_meta("routine_done", {}, path).get((day or date.today()).isoformat(), {})


def toggle(item, day=None, path=None):
    """Tick or untick one item for the day. Returns that day's ticks."""
    if not KEY.fullmatch(item or ""):
        raise ValueError("bad routine item")
    d = (day or date.today()).isoformat()
    with db.tx(path):
        allx = db.get_meta("routine_done", {}, path)
        today = allx.setdefault(d, {})
        if item in today:
            del today[item]
        else:
            today[item] = datetime.now().astimezone().strftime("%H:%M")
        keep = dict(sorted(allx.items())[-60:])  # a short history is enough
        db.put_meta("routine_done", keep, path)
    return today
