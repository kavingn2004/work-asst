"""The owner's notes (kind "note" in data/work.db): free text like a .txt file, on the /notes page.

A note: {id, title, text, updated: "YYYY-MM-DD HH:MM", pos}; with no title the page shows its first line.
Listed by pos (the owner moves notes up and down); a new note goes on top. Notes from before pos keep newest-first.
"""
import uuid
from datetime import datetime

from app import db


def all_(path=None):
    newest = sorted(db.get_all("note", path).values(), key=lambda n: n["updated"], reverse=True)
    return sorted(newest, key=lambda n: n.get("pos", 0))  # stable: equal pos stays newest-first


def save(text, nid="", title="", path=None):
    """Add a note, or replace the text of note `nid` (kept as typed; an existing note may be emptied)."""
    text, title = text or "", (title or "").strip()
    if (not nid and not (text.strip() or title)) or len(text) > 200_000:
        raise ValueError("note: 1 to 200000 characters")
    if len(title) > 120:
        raise ValueError("note name: up to 120 characters")
    with db.tx(path):
        old = db.get_doc("note", nid, path)[0] if nid else None
        if nid and not old:
            raise ValueError("no such note")
        pos = old.get("pos", 0) if old else min([n.get("pos", 0) for n in db.get_all("note", path).values()] + [0]) - 1
        n = {"id": nid or uuid.uuid4().hex[:10], "title": title, "text": text, "updated": datetime.now().strftime("%Y-%m-%d %H:%M"), "pos": pos}
        db.put_doc("note", n["id"], n, path)
    return n


def move(nid, way, path=None):
    """Swap a note with the one above ("up") or below ("down"); the whole list is renumbered 0..n-1. Returns the new order."""
    if way not in ("up", "down"):
        raise ValueError("way: up or down")
    with db.tx(path):
        order = all_(path)
        i = next((k for k, n in enumerate(order) if n["id"] == nid), None)
        if i is None:
            raise ValueError("no such note")
        j = i - 1 if way == "up" else i + 1
        if 0 <= j < len(order):
            order[i], order[j] = order[j], order[i]
        for k, n in enumerate(order):
            if n.get("pos") != k:
                db.put_doc("note", n["id"], {**n, "pos": k}, path)
    return [n["id"] for n in order]


def delete(nid, path=None):
    with db.tx(path):
        db.put_all("note", {k: v for k, v in db.get_all("note", path).items() if k != nid}, path)
