"""Drafts (BHA, Jira, Stacx): parse sections, stamp first-seen times, edit / clear / undo.

Each tab's text is one row in data/work.db (kind "draft"); DbFile stands in for the old .txt file, so the section
logic from ~/projects/bha/draft_ui.py is unchanged. Moved off ~/projects/bha/draft.txt etc. on 2026-12-05.

Write drafts from a shell (Claude does this for check-ins and replies):
  python3 -m app.drafts list                       sections of every tab
  python3 -m app.drafts show bha [N]               whole tab, or section N
  python3 -m app.drafts add bha "Title" < body.txt new section at the top
  python3 -m app.drafts set bha N < body.txt       replace section N's body
  python3 -m app.drafts clear bha N                delete section N
  python3 -m app.drafts export bha > file / import bha < file   whole text out / in
"""
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home()
class DbFile:
    """A draft tab that looks like a text file (read_text / write_text / exists / stat) but lives in the database."""

    def __init__(self, tab, path=None):
        self.tab, self.path, self.name = tab, path, f"{tab} drafts"

    def __str__(self):
        return f"work asst database · {self.name}"

    def exists(self):
        return True

    def read_text(self):
        from app import db
        return (db.get_doc("draft", self.tab, self.path)[0] or {}).get("text", "")

    def write_text(self, text):
        from app import db
        db.put_doc("draft", self.tab, {"text": text}, self.path)

    def stat(self):
        from app import db
        from datetime import datetime
        updated = db.get_doc("draft", self.tab, self.path)[1]
        return type("Stat", (), {"st_mtime": datetime.fromisoformat(updated).timestamp() if updated else time.time()})


FILES = {"bha": ("BHA drafts", DbFile("bha")), "jira": ("Jira drafts", DbFile("jira")), "stacx": ("Stacx drafts", DbFile("stacx"))}
OLD_FILES = {"bha": HOME / "projects/bha/draft.txt", "jira": HOME / "projects/bha/jira_draft.txt",
             "stacx": HOME / "projects/stacx/draft.txt"}  # the .txt files before 2026-12-05
DUE = re.compile(r"due (\d{4}-\d{2}-\d{2})")   # "… - due 2026-12-07" in a section title
RULE = re.compile(r"^[=-]{10,}$")
TIMES = None  # database file for the generated times (meta "draft_times": {tab: {title: first seen}}); None: data/work.db
OLD_TIMES = HOME / "projects/bha/.draft_times.json"


def read(f):
    return f.read_text() if f.exists() else ""


def is_rule(s):
    return bool(RULE.match(s.strip()))


def parse(text):
    """Return (lines, [(title, start_line, body_start, end_line)]) — end is exclusive."""
    lines = text.split("\n")
    starts = []  # (line index, title, header length)
    for i, line in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        nxt2 = lines[i + 2] if i + 2 < len(lines) else ""
        prev = lines[i - 1] if i > 0 else ""
        if is_rule(line) and nxt.strip() and not is_rule(nxt) and is_rule(nxt2):
            starts.append((i, nxt.strip(), 3))           # ==== / title / ====
        elif line.strip() and not is_rule(line) and is_rule(nxt) and not is_rule(prev):
            starts.append((i, line.strip(), 2))          # title / ----
    sections = []
    for n, (i, title, hlen) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(lines)
        sections.append((title, i, i + hlen, end))
    return lines, sections


def stamp(tab, f, titles, path=None):
    """When each section title was first seen: the file's last-change time at that moment.
    Titles present on the very first run get None (their real time is not known)."""
    from app import db  # here, not at the top: db imports nothing from drafts, but loops imports drafts
    path = path or TIMES
    data = db.get_meta("draft_times", {}, path)
    first = tab not in data
    seen = data.setdefault(tab, {})
    mtime = f.stat().st_mtime if f.exists() else time.time()
    new = [t for t in titles if t not in seen]
    for t in new:
        seen[t] = None if first else mtime
    if new or first:
        db.put_meta("draft_times", data, path)
    return seen


def migrate_times(old=OLD_TIMES, new=None):
    """Copy the old draft_ui.py generated-times file into the database once, only if it has none. Never deletes old."""
    from app import db
    if db.get_meta("draft_times", None, new) is not None or not old.exists():
        return False
    db.put_meta("draft_times", json.loads(old.read_text()), new)
    return True


def due_badge(title, today=None):
    """('Due Mon 07 Dec', 'late'|'today'|'') from a 'due YYYY-MM-DD' in the title; ('', '') if none."""
    m = DUE.search(title)
    if not m:
        return "", ""
    try:
        d = time.strptime(m.group(1), "%Y-%m-%d")
    except ValueError:
        return "", ""
    today = today or time.strftime("%Y-%m-%d")
    state = "late" if m.group(1) < today else "today" if m.group(1) == today else ""
    return ("Overdue · " if state == "late" else "Due today · " if state == "today" else "Due ") + time.strftime("%a %d %b", d), state


URGENT = re.compile(r"\burgent\b", re.I)
REPLY = re.compile(r"^\s*(reply|close msg)\s*:\s*$", re.I | re.M)
PARTS = re.compile(r"^\s*(about loop|about|ask|how to close|close msg|reply)\s*:\s*$", re.I | re.M)
STATES = {"late": (0, "Overdue"), "today": (1, "Today"), "urgent": (2, "Urgent"), "later": (3, "Later")}


def urgency(title, today=None):
    """(state, label, sort key, 'Mon 07 Dec · in 3 days') for a card with 'due' in its title."""
    today = today or time.strftime("%Y-%m-%d")
    m = DUE.search(title)
    if not m:
        return ("urgent" if URGENT.search(title) else "later"), "", ("9999", ""), ""
    due = m.group(1)
    try:
        d = time.mktime(time.strptime(due, "%Y-%m-%d"))
        days = round((d - time.mktime(time.strptime(today, "%Y-%m-%d"))) / 86400)
    except ValueError:
        return "later", "", ("9999", ""), ""
    state = "late" if days < 0 else "today" if days == 0 else "urgent" if days == 1 or URGENT.search(title) else "later"
    left = (f"{-days} day{'s' if days < -1 else ''} late" if days < 0 else "due today" if days == 0
            else "tomorrow" if days == 1 else f"in {days} days")
    return state, time.strftime("%a %d %b", time.localtime(d)), (str(STATES[state][0]), due), left


def split_ask_reply(body):
    """('what they asked', 'my reply') from a body with an optional 'ASK:' line and a 'REPLY:' line."""
    m = REPLY.search(body)
    ask, reply = (body[:m.start()], body[m.end():]) if m else (body, "")
    ask = re.sub(r"^\s*ask\s*:\s*\n", "", ask.strip(), flags=re.I)
    return ask.strip(), reply.strip()


def split_parts(body):
    """{'about','how','close'} from a body with 'About loop:', 'How to close:', 'Close msg:' lines
    ('Ask:' and 'Reply:' from the older layout count as About and Close msg)."""
    key = {"about loop": "about", "about": "about", "ask": "about", "how to close": "how", "close msg": "close", "reply": "close"}
    out, cur, pos = {"about": "", "how": "", "close": ""}, "about", 0
    for m in PARTS.finditer(body):
        out[cur] += body[pos:m.start()]
        cur, pos = key[m.group(1).lower()], m.end()
    out[cur] += body[pos:]
    return {k: v.strip() for k, v in out.items()}


def add_section(f, title, body):
    """Put a new section at the top of the file."""
    head = "=" * 50 + "\n" + title.strip() + "\n" + "=" * 50 + "\n\n" + body.strip() + "\n\n"
    f.write_text(head + read(f))


def when(ts):
    return time.strftime("%d %b %H:%M", time.localtime(ts)) if ts else ""


def edit_section(f, i, body):
    """Replace section i's body; other sections untouched. IndexError/ValueError on a bad i."""
    lines, sections = parse(read(f))
    _, start, body_start, end = sections[int(i)]
    tail = ["", "", ""] if end < len(lines) else [""]
    new = body.replace("\r\n", "\n").strip().split("\n")
    f.write_text("\n".join(lines[:body_start] + [""] + new + tail + lines[end:]))


def clear_section(f, i):
    """Delete section i (header and body). IndexError/ValueError on a bad i."""
    lines, sections = parse(read(f))
    _, start, body_start, end = sections[int(i)]
    f.write_text("\n".join(lines[:start] + lines[end:]))


def clear_all(f):
    if read(f):
        f.write_text("")


class History:
    """Per-tab undo/redo stacks of whole-file text.
    shortcut: kept in memory, so lost when the server stops (same as draft_ui.py)."""

    def __init__(self, tabs):
        self.undo_stack = {k: [] for k in tabs}
        self.redo_stack = {k: [] for k in tabs}

    def push(self, tab, text):
        self.undo_stack[tab].append(text)
        self.redo_stack[tab].clear()

    def _move(self, src, dst, f):
        if src:
            dst.append(read(f))
            f.write_text(src.pop())

    def undo(self, tab, f):
        self._move(self.undo_stack[tab], self.redo_stack[tab], f)

    def redo(self, tab, f):
        self._move(self.redo_stack[tab], self.undo_stack[tab], f)

    def forget(self, tab):
        self.undo_stack[tab].clear()
        self.redo_stack[tab].clear()


def import_txt(files=None):
    """One-time move of the old .txt drafts into the database. A tab that already has text is left alone."""
    out = {}
    for tab, f in (files or OLD_FILES).items():
        if f.exists() and not FILES[tab][1].read_text():
            FILES[tab][1].write_text(f.read_text())
            out[tab] = len(f.read_text())
    return out


def main(argv=None):
    import sys
    a = list(sys.argv[1:] if argv is None else argv)
    cmd, tab = (a + ["", ""])[:2]
    if cmd == "list":
        for k, (title, f) in FILES.items():
            _, secs = parse(read(f))
            print(f"{k}: {title}")
            for n, sec in enumerate(secs):
                print(f"  {n}. {sec[0]}")
        return 0
    if tab not in FILES:
        print(__doc__, file=sys.stderr)
        return 2
    f = FILES[tab][1]
    if cmd == "show":
        if len(a) > 2:
            lines, secs = parse(read(f))
            _, _, b, e = secs[int(a[2])]
            print("\n".join(lines[b:e]).strip())
        else:
            print(read(f), end="")
    elif cmd == "export":
        sys.stdout.write(read(f))
    elif cmd == "import":
        f.write_text(sys.stdin.read())
    elif cmd == "add" and len(a) > 2:
        add_section(f, a[2], sys.stdin.read())
    elif cmd == "set" and len(a) > 2:
        edit_section(f, a[2], sys.stdin.read())
    elif cmd == "clear" and len(a) > 2:
        clear_section(f, a[2])
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
