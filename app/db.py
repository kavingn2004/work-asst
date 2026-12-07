"""data/work.db: one SQLite file for everything work asst keeps, drafts included.

Tables
  docs(kind, id, body, updated)   one JSON document per row. kind: item (loop/watch), jira, repo, project,
                                  draft (id bha / jira / stacx, body {"text": the whole drafts text of that tab})
  meta(key, body)                 small JSON values: loops_meta, jira_last_pull, draft_times
  history(n, at, kind, id, op, body)  every insert / update / delete of a doc, with the new body
  search(kind, id, text)          FTS5 full-text index over the docs, for the chat bot

Writers (the page, the hourly pull, Jira, repos, Slack) each run inside tx(): BEGIN IMMEDIATE takes the write lock,
so two writers queue instead of overwriting each other. WAL mode lets the page read while one writes.
"""
import contextlib
import contextvars
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = Path(os.environ.get("WA_DB", ROOT / "data/work.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (kind TEXT NOT NULL, id TEXT NOT NULL, body TEXT NOT NULL, updated TEXT NOT NULL,
                                 PRIMARY KEY (kind, id));
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history (n INTEGER PRIMARY KEY, at TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL,
                                    op TEXT NOT NULL, body TEXT);
CREATE INDEX IF NOT EXISTS history_doc ON history (kind, id);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5 (kind UNINDEXED, id UNINDEXED, text);
"""
# Which fields of each kind go into the search index.
SEARCH_FIELDS = {
    "item": ("id", "title", "about", "how_to_close", "close_msg", "status"),
    "jira": ("key", "summary", "status", "parent", "project_name"),
    "jira_team": ("key", "summary", "status", "assignee"),
    "repo": ("repo",),
    "project": ("about", "done", "working", "todo", "blockers"),
    "draft": ("text",),
}

# Stamps every pull rewrites; a change in only these is stored but not written to history.
VOLATILE = {"last_pulled", "at"}

_active = contextvars.ContextVar("wa_db_tx", default=None)  # (path, connection) of the open tx(), if any


def connect(path=None):
    path = Path(path or DB)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30, isolation_level=None)  # autocommit; tx() opens transactions itself
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")
    con.executescript(SCHEMA)
    return con


@contextlib.contextmanager
def tx(path=None):
    """One write transaction. Nested calls for the same file reuse it, so load -> change -> save stays atomic."""
    path = Path(path or DB)
    cur = _active.get()
    if cur and cur[0] == path:
        yield cur[1]
        return
    con = connect(path)
    token = _active.set((path, con))
    try:
        con.execute("BEGIN IMMEDIATE")
        yield con
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:  # BEGIN itself may have failed (database locked): keep that error, not a rollback error
            con.execute("ROLLBACK")
        raise
    finally:
        _active.reset(token)
        con.close()


@contextlib.contextmanager
def reader(path=None):
    """The open transaction's connection when inside tx(), else a fresh one."""
    path = Path(path or DB)
    cur = _active.get()
    if cur and cur[0] == path:
        yield cur[1]
        return
    if not path.exists():  # reading never creates a database: no file means no data yet
        yield None
        return
    con = connect(path)
    try:
        yield con
    finally:
        con.close()


def get_all(kind, path=None):
    with reader(path) as con:
        if con is None:
            return {}
        return {i: json.loads(b) for i, b in con.execute("SELECT id, body FROM docs WHERE kind = ?", (kind,))}


def get_doc(kind, id_, path=None):
    """(doc, updated) of one row, or (None, None)."""
    with reader(path) as con:
        row = con.execute("SELECT body, updated FROM docs WHERE kind = ? AND id = ?", (kind, id_)).fetchone() if con else None
    return (json.loads(row[0]), row[1]) if row else (None, None)


def put_doc(kind, id_, doc, path=None):
    """Insert or replace one row, leaving the other rows of this kind alone."""
    with tx(path):
        put_all(kind, {**get_all(kind, path), id_: doc}, path)


def get_meta(key, default=None, path=None):
    with reader(path) as con:
        row = con.execute("SELECT body FROM meta WHERE key = ?", (key,)).fetchone() if con else None
    return json.loads(row[0]) if row else default


def put_meta(key, value, path=None):
    with tx(path) as con:
        con.execute("INSERT INTO meta (key, body) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET body = excluded.body",
                    (key, json.dumps(value, sort_keys=True, ensure_ascii=False)))


def _strip(doc):
    return {k: v for k, v in doc.items() if k not in VOLATILE} if isinstance(doc, dict) else doc


def _text(kind, doc):
    return " ".join(str(doc.get(f) or "") for f in SEARCH_FIELDS.get(kind, ()))


def put_all(kind, docs, path=None, now=None):
    """Make the stored docs of this kind equal to `docs` ({id: dict}). Only changed rows are written and logged."""
    at = now or datetime.now().astimezone().isoformat(timespec="seconds")
    with tx(path) as con:
        old = {i: b for i, b in con.execute("SELECT id, body FROM docs WHERE kind = ?", (kind,))}
        for id_, doc in docs.items():
            body = json.dumps(doc, sort_keys=True, ensure_ascii=False)
            if old.get(id_) == body:
                continue
            op = "update" if id_ in old else "insert"
            con.execute("INSERT INTO docs (kind, id, body, updated) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(kind, id) DO UPDATE SET body = excluded.body, updated = excluded.updated",
                        (kind, id_, body, at))
            if op == "update" and _strip(json.loads(old[id_])) == _strip(doc):
                continue  # only a pull stamp moved: nothing worth a history row or a new search entry
            con.execute("INSERT INTO history (at, kind, id, op, body) VALUES (?, ?, ?, ?, ?)", (at, kind, id_, op, body))
            con.execute("DELETE FROM search WHERE kind = ? AND id = ?", (kind, id_))
            con.execute("INSERT INTO search (kind, id, text) VALUES (?, ?, ?)", (kind, id_, _text(kind, doc)))
        for id_ in old.keys() - docs.keys():
            con.execute("DELETE FROM docs WHERE kind = ? AND id = ?", (kind, id_))
            con.execute("INSERT INTO history (at, kind, id, op, body) VALUES (?, ?, ?, 'delete', NULL)", (at, kind, id_))
            con.execute("DELETE FROM search WHERE kind = ? AND id = ?", (kind, id_))


def search(query, limit=20, path=None):
    """Full-text search over every kind: [(kind, id, snippet)], best match first."""
    with reader(path) as con:
        if con is None:
            return []
        return con.execute("SELECT kind, id, snippet(search, 2, '[', ']', '…', 12) FROM search WHERE search MATCH ? "
                           "ORDER BY rank LIMIT ?", (query, limit)).fetchall()


def import_json(data_dir=None, path=None):
    """One-time move from the old data/*.json files. Skipped if the database already has docs. Returns counts."""
    data_dir = Path(data_dir or ROOT / "data")
    with tx(path) as con:
        if con.execute("SELECT COUNT(*) FROM docs").fetchone()[0]:
            return {}
        read = lambda n: json.loads((data_dir / n).read_text()) if (data_dir / n).exists() else None  # noqa: E731
        counts = {}
        if (lo := read("loops.json")):
            put_all("item", lo["items"], path)
            put_meta("loops_meta", lo["meta"], path)
            counts["item"] = len(lo["items"])
        if (ji := read("jira.json")):
            put_all("jira", {i["key"]: i for i in ji["issues"]}, path)
            put_meta("jira_last_pull", ji["meta"].get("last_pull"), path)
            counts["jira"] = len(ji["issues"])
        if (rp := read("repos.json")):
            put_all("repo", rp, path)
            counts["repo"] = len(rp)
        if (pj := read("projects.json")):
            put_all("project", pj, path)
            counts["project"] = len(pj)
        if (dt := read("draft_times.json")):
            put_meta("draft_times", dt, path)
            counts["draft_times"] = 1
        return counts


if __name__ == "__main__":
    print(import_json() or "database already has data; nothing imported")
