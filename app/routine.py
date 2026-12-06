"""Kavin's daily routine checklist: which items are done today (meta "routine_done": {date: {item: time done}}).

The list itself lives in the page (web/src/Bell.tsx ROUTINE); this only keeps the ticks, per day, last 60 days.
"""
import re
from datetime import date, datetime

from app import db

KEY = re.compile(r"[a-z0-9-]{2,40}")
JIRA_KEY = re.compile(r"[A-Z][A-Z0-9]+-\d+")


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


def tasks_on(day=None, path=None):
    """Jira keys Kavin picked as the day's tasks (one 'Task update' item each)."""
    return db.get_meta("routine_tasks", {}, path).get((day or date.today()).isoformat(), [])


def set_task(key, add=True, day=None, path=None):
    """Add or remove one of the day's tasks. Returns that day's list."""
    key = (key or "").strip().upper()
    if not JIRA_KEY.fullmatch(key):
        raise ValueError("task key looks like BHA-463")
    d = (day or date.today()).isoformat()
    with db.tx(path):
        allx = db.get_meta("routine_tasks", {}, path)
        cur = [k for k in allx.get(d, []) if k != key] + ([key] if add else [])
        allx[d] = cur
        db.put_meta("routine_tasks", dict(sorted(allx.items())[-60:]), path)
    return cur
