"""The owner's notes (kind "note" in data/work.db): free text like a .txt file, on the /notes page.

A note: {id, title, text, updated: "YYYY-MM-DD HH:MM"}; with no title the page shows its first line. Newest first.
"""
import uuid
from datetime import datetime

from app import db


def all_(path=None):
    return sorted(db.get_all("note", path).values(), key=lambda n: n["updated"], reverse=True)


def save(text, nid="", title="", path=None):
    """Add a note, or replace the text of note `nid` (kept as typed; an existing note may be emptied)."""
    text, title = text or "", (title or "").strip()
    if (not nid and not (text.strip() or title)) or len(text) > 200_000:
        raise ValueError("note: 1 to 200000 characters")
    if len(title) > 120:
        raise ValueError("note name: up to 120 characters")
    with db.tx(path):
        if nid and not db.get_doc("note", nid, path)[0]:
            raise ValueError("no such note")
        n = {"id": nid or uuid.uuid4().hex[:10], "title": title, "text": text, "updated": datetime.now().strftime("%Y-%m-%d %H:%M")}
        db.put_doc("note", n["id"], n, path)
    return n


def delete(nid, path=None):
    with db.tx(path):
        db.put_all("note", {k: v for k, v in db.get_all("note", path).items() if k != nid}, path)
