"""Project summaries (kind "project" in data/work.db): the written summary of each project (About, Done, Working on, Still to do, Blockers).

Written by Claude on request from all sources (Jira, loops, Slack, sheets) and editable on the page.
The live lists under it (Jira tasks, loops) are not stored here; the page builds them from the other files.
"""
import json
import os
from datetime import datetime
from pathlib import Path

from app import db, repos

ROOT = Path(__file__).resolve().parent.parent
NAMES = tuple(repos.REPOS)  # WA_REPOS in .env
FIELDS = ("about", "done", "working", "todo", "blockers")


def load(path=None):
    data = db.get_all("project", path)
    return {n: {**{f: "" for f in FIELDS}, "updated_at": None, "updated_by": None, **data.get(n, {})} for n in NAMES}


def save_one(name, fields, by, path=None, now=None):
    """Replace one project's summary text. Raises ValueError for an unknown project or field."""
    if name not in NAMES:
        raise ValueError(f"unknown project: {name}")
    if set(fields) - set(FIELDS):
        raise ValueError(f"unknown fields: {sorted(set(fields) - set(FIELDS))}")
    with db.tx(path):
        data = load(path)
        data[name].update({k: (v or "").strip() for k, v in fields.items()},
                          updated_at=(now or datetime.now().astimezone()).isoformat(timespec="seconds"), updated_by=by)
        db.put_all("project", data, path)
    return data[name]
