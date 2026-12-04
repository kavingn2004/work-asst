"""Draft .txt files: parse sections, stamp first-seen times, edit / clear / undo.

Moved from ~/projects/bha/draft_ui.py with the logic unchanged; the handler's edit/clear/undo
steps are pulled out into functions so they can be tested.
"""
import json
import os
import re
import shutil
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home()
FILES = {"bha": ("BHA drafts", Path(os.environ.get("WA_BHA_DRAFT", HOME / "projects/bha/draft.txt"))),
         "jira": ("Jira drafts", Path(os.environ.get("WA_JIRA_DRAFT", HOME / "projects/bha/jira_draft.txt"))),
         "stacx": ("Stacx drafts", Path(os.environ.get("WA_STACX_DRAFT", HOME / "projects/stacx/draft.txt")))}
DUE = re.compile(r"due (\d{4}-\d{2}-\d{2})")   # "… - due 2026-12-07" in a section title
RULE = re.compile(r"^[=-]{10,}$")
TIMES = Path(os.environ.get("WA_TIMES", ROOT / "data/draft_times.json"))  # {tab: {title: first seen}}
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
    path = path or TIMES
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}
    first = tab not in data
    seen = data.setdefault(tab, {})
    mtime = f.stat().st_mtime if f.exists() else time.time()
    new = [t for t in titles if t not in seen]
    for t in new:
        seen[t] = None if first else mtime
    if new or first:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(path)
    return seen


def migrate_times(old=OLD_TIMES, new=None):
    """Copy the old generated-times file once, only if the new one is missing. Never deletes old."""
    new = new or TIMES
    if new.exists() or not old.exists():
        return False
    shutil.copyfile(old, new)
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
