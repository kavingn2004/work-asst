"""The bot's only tools: an MCP server over stdio that Claude CLI starts for each bot message.

Read tools look at data/work.db. "propose_*" tools change nothing: they queue an action (kind "action") that the owner
applies or discards on the Bot page. The chat id comes from WA_BOT_SID.
Protocol: JSON-RPC 2.0, one JSON object per line (MCP stdio transport).
"""
import json
import shlex
import os
import re
import sys
import uuid
from datetime import date, datetime

from app import config, db, drafts, jira, loops, notes, projects, reminders, repos, sources

SID = os.environ.get("WA_BOT_SID", "")
LOOP_FILTERS = ("all", "ready", "overdue", "today", "urgent", "later", "closed")


def _brief(it, today):
    return {"id": it["id"], "short": loops.short_id(it["id"]), "kind": it.get("kind"), "title": it.get("title"),
            "state": loops.state(it, today), "due": it.get("due"), "when": loops.when_text(it, today),
            "status": it.get("status"), "has_close_msg": bool(it.get("close_msg"))}


def _find_item(data, id_):
    if id_ in data["items"]:
        return id_
    hits = [i for i in data["items"] if loops.short_id(i).upper() == id_.upper() or i.upper().endswith("-" + id_.upper())]
    if len(hits) == 1:
        return hits[0]
    raise ValueError(f"no single loop or watch matches {id_!r}" + (f" (matches: {hits[:5]})" if hits else ""))


# ---- read tools

def t_today():
    return {"today": date.today().isoformat(), "now": datetime.now().astimezone().isoformat(timespec="minutes")}


def t_search(query, limit=15):
    rows = db.search(query, min(int(limit), 40))
    return [{"kind": k, "id": i, "snippet": s} for k, i, s in rows]


def t_list_loops(filter="all", kind="", limit=60):
    if filter not in LOOP_FILTERS:
        raise ValueError(f"filter must be one of {LOOP_FILTERS}")
    today = date.today()
    items = sorted(loops.load()["items"].values(), key=lambda i: loops.sort_key(i, today))
    def keep(it):
        st = loops.state(it, today)
        ok = {"all": st != "closed", "ready": st != "closed" and bool(it.get("close_msg")), "closed": st == "closed"}.get(filter, st == filter)
        return ok and (not kind or it.get("kind") == kind)
    out = [_brief(i, today) for i in items if keep(i)]
    return {"count": len(out), "items": out[:int(limit)]}


def t_get_loop(id):
    data = loops.load()
    it = data["items"][_find_item(data, id)]
    return {**it, "state": loops.state(it, date.today()), "when": loops.when_text(it, date.today())}


def t_dashboard_loop(id):
    """The loop or watch as the BHA dashboard has it right now (read through the logged-in Chrome, GET only)."""
    from datetime import datetime
    from app import pull
    want = str(id).strip().upper()
    hit = lambda v: bool(v) and (v.upper() == want or v.upper().endswith("-" + want))
    res = pull.cdp_fetch_all()
    out = {"read_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    for route, key, idk, name in ((pull.ROUTES[0], "loops", "loop_id", "loop"), (pull.ROUTES[1], "watches", "watch_id", "watch"),
                                  (pull.ROUTES[2], "rows", "loop_id", "blocker")):
        status, _, text = res.get(route, (0, "", ""))
        if status != 200:
            out[name + "_error"] = f"HTTP {status} from {route}" if status else f"not read: {route}"
            continue
        row = next((r for r in json.loads(text).get(key) or [] if hit(r.get(idk))), None)
        if row:
            out[name] = row
    if not any(k in out for k in ("loop", "watch")):
        out["note"] = f"{id} is not in the dashboard's open loops or watches (closed, or not this id)"
    return out


def t_list_jira(category="open", project="", limit=60):
    issues = jira.load()["issues"]
    test = {"open": lambda t: t["category"] != "done", "done": lambda t: t["category"] == "done", "all": lambda t: True,
            "new": lambda t: t["category"] == "new", "indeterminate": lambda t: t["category"] == "indeterminate"}
    if category not in test:
        raise ValueError(f"category must be one of {sorted(test)}")
    out = [{k: t.get(k) for k in ("key", "summary", "status", "category", "due", "updated", "resolved", "parent", "labels", "types", "steps", "in_order", "url")}
           for t in issues if test[category](t) and (not project or project.lower() in f"{t['summary']} {t.get('parent') or ''}".lower())]
    return {"count": len(out), "issues": out[:int(limit)], "last_sync": jira.load()["meta"]["last_pull"]}


def t_get_project(name):
    p = projects.load()
    if name not in p:
        raise ValueError(f"project must be one of {list(p)}")
    r = repos.load().get(name, {})
    return {"summary": p[name], "repo": r.get("repo"), "open_prs": [(x["number"], x["title"]) for x in r.get("open", [])],
            "recent_merges": [(x["number"], x["title"], (x.get("merged") or "")[:10]) for x in r.get("merged", [])]}


def t_list_drafts(tab="bha"):
    f = drafts.FILES[tab][1]
    return [{"n": n, "title": s[0]} for n, s in enumerate(drafts.parse(drafts.read(f))[1])]


def t_get_draft(tab, n):
    lines, secs = drafts.parse(drafts.read(drafts.FILES[tab][1]))
    title, _, b, e = secs[int(n)]
    return {"title": title, "body": "\n".join(lines[b:e]).strip()}


def t_history(kind, id, limit=10):
    with db.reader() as con:
        if con is None:
            return []
        rows = con.execute("SELECT at, op, body FROM history WHERE kind = ? AND id = ? ORDER BY n DESC LIMIT ?",
                           (kind, id, int(limit))).fetchall()
    return [{"at": a, "op": o, "body": json.loads(b) if b else None} for a, o, b in rows]


# ---- propose tools: queue only

def _propose(type_, args, why):
    aid = uuid.uuid4().hex[:12]
    db.put_doc("action", aid, {"id": aid, "sid": SID, "type": type_, "args": args, "why": why, "status": "pending",
                               "at": datetime.now().astimezone().isoformat(timespec="seconds")})
    return {"proposed": aid, "status": "waiting for the owner to press Apply on the Bot page; nothing has changed yet"}


def t_propose_add_draft(tab, title, body, why=""):
    if tab not in drafts.FILES:
        raise ValueError("tab must be bha, jira or stacx")
    return _propose("add_draft", {"tab": tab, "title": title, "body": body}, why)


def t_propose_set_close_msg(id, text, why=""):
    return _propose("set_close_msg", {"id": _find_item(loops.load(), id), "text": text}, why)


def t_propose_set_due(id, due, why=""):
    loops._check_due(due or None)
    return _propose("set_due", {"id": _find_item(loops.load(), id), "due": due or None}, why)


EDITABLE = ("how_to_close", "about", "close_msg", "due", "urgent")


def t_propose_edit_loop(id, fields, why=""):
    """Any of the owner fields of a loop or watch in one proposal."""
    if not isinstance(fields, dict) or not fields or set(fields) - set(EDITABLE):
        raise ValueError(f"fields: a non-empty object with any of {EDITABLE}")
    if "due" in fields:
        fields["due"] = fields["due"] or None
        loops._check_due(fields["due"])
    if "urgent" in fields:
        fields["urgent"] = bool(fields["urgent"])
    return _propose("edit_loop", {"id": _find_item(loops.load(), id), "fields": fields}, why)


def t_propose_move_jira(key, to, why=""):
    """Checks the move is possible now; the move itself happens only when the owner presses Apply."""
    key = sources._key(key)
    ts = sources.jira_transitions(key)
    hit = next((t for t in ts if to.lower() in ((t["to"] or "").lower(), t["name"].lower())), None)
    if not hit:
        raise ValueError(f"{key} cannot move to {to!r} now; possible: {sorted({t['to'] for t in ts})}")
    cur = next((i.get("status") for i in jira.load()["issues"] if i["key"] == key), None)
    return _propose("move_jira", {"key": key, "from": cur, "to": hit["to"] or hit["name"]}, why)


def t_list_reminders(include_done=False):
    return [r for r in reminders.all_() if include_done or not r["done"]]


def t_propose_add_reminder(text, at, repeat="none", why=""):
    """at: YYYY-MM-DDTHH:MM in Kavin's local time (IST). repeat: none or weekdays."""
    at = (at or "").strip().replace(" ", "T")[:16]
    datetime.strptime(at, "%Y-%m-%dT%H:%M")
    if repeat not in ("none", "weekdays") or not (text or "").strip():
        raise ValueError("text needed; repeat: none or weekdays")
    return _propose("add_reminder", {"text": text.strip()[:300], "at": at, "repeat": repeat}, why)


# Every new task names its project, in the title and as a label (owner's rule, 06.12.2026).
PROJECT_TAGS = {"VFARM": "vfarm", "VFARM EDGE": "vfarm-edge", "RAG": "rag", "CRM": "crm"}


TASK_TYPES = ("Implementation", "Plan", "Documentation", "Review", "Reporting", "Fixing", "Physical")


def typed(kind, labels):
    """Add the task-type label (required). Any other type label is dropped so a task has exactly one."""
    k = (kind or "").strip().capitalize()
    if k == "Physcial":
        k = "Physical"
    if k not in TASK_TYPES:
        raise ValueError(f"task type is required: one of {list(TASK_TYPES)}. Ask Kavin if it is not clear.")
    return [l for l in labels if l.lower() not in jira.TYPES] + [k.lower()]


def tagged(project, summary, labels):
    """'[TAG] - title' and the project label added; a tag already at the start of the title is replaced, not doubled."""
    tag = (project or "").strip().upper().replace("_", " ").replace("-", " ")
    if tag == "BHARAG":
        tag = "RAG"
    if tag not in PROJECT_TAGS:
        raise ValueError(f"project is required: one of {list(PROJECT_TAGS)}. Ask Kavin which one if it is not clear.")
    title = re.sub(r"^\s*(\[[^\]]+\]\s*)+-?\s*", "", summary or "").strip()
    if not title:
        raise ValueError("summary needed")
    labels = [l for l in (labels or []) if l.lower() not in PROJECT_TAGS.values()]
    return tag, f"[{tag}] - {title}", [PROJECT_TAGS[tag]] + labels


def t_propose_create_jira(summary, project, type, description="", due="", assignee="me", labels=None, parent="", status="", why=""):
    """Checks everything now (project tag, task type, dates, person, parent); created only when the owner presses Apply."""
    tag, summary, labels = tagged(project, summary, labels)
    labels = typed(type, labels)
    if due:
        loops._check_due(due)
    if (assignee or "me").strip().lower() in ("me", "kavin", "myself", ""):
        person = sources.jira_myself()
    else:
        hits = sources.jira_find_user(assignee)
        if len(hits) != 1:
            raise ValueError(f"assignee {assignee!r} matches {len(hits)} people: {[h['name'] for h in hits][:6]}; use the full name")
        person = hits[0]
    if parent:
        parent = sources._key(parent)
    return _propose("create_jira", {"project": "BHA", "tag": tag, "type": labels[-1], "summary": summary, "description": description or "", "due": due or None,
                                    "assignee_id": person["account_id"], "assignee": person["name"],
                                    "labels": labels, "parent": parent or None, "status": status or None}, why)


def t_propose_tag_jira(key, project="", type="", why=""):
    """Give an existing task its project tag ('[TAG] - title' + label) and/or its task-type label. Applied only on Apply."""
    key = sources._key(key)
    cur = sources.jira_issue(key)
    summary, labels, tag = None, [], None
    if project:
        tag, summary, labels = tagged(project, cur["summary"], [])
    if type:
        labels = typed(type, labels)
    if not labels:
        raise ValueError("give a project and/or a type")
    return _propose("edit_jira", {"key": key, "from": cur["summary"], "summary": summary, "add_labels": labels, "tag": tag}, why)


COMMENT_KINDS = {"repo": "Repo & branch", "done": "What have done", "git": "Git detail"}


def t_propose_jira_comment(key, kind, text, why=""):
    """Queue one of the three required comments (repo, done, git) for a task; posted only on Apply."""
    key = sources._key(key)
    if kind not in COMMENT_KINDS:
        raise ValueError(f"kind: one of {list(COMMENT_KINDS)}")
    if not jira.STEPS[kind].search(text or ""):
        raise ValueError(f"the {COMMENT_KINDS[kind]} comment must be recognisable: " +
                         {"repo": "include 'Repo & Brach: <repo> / <branch>'", "done": "start with 'What have done:'",
                          "git": "include 'branch:', 'commit:' and 'PR:' lines"}[kind])
    return _propose("comment_jira", {"key": key, "kind": kind, "text": text.strip()}, why)


def attach_names(paths):
    """Jira file names: the file name, or folder_file when two picked files share a name (v1/x.svg, v2/x.svg)."""
    base = [p.rstrip("/").rsplit("/", 1)[-1] for p in paths]
    return ["_".join(p.rstrip("/").split("/")[-2:]) if base.count(b) > 1 else b for p, b in zip(paths, base)]


def t_propose_attach_jira(key, project, paths, branch="", why=""):
    """Checks the files are on the branch now and pins that commit; uploaded to Jira only when the owner presses Apply."""
    key = sources._key(key)
    if not paths or len(paths) > 20:
        raise ValueError("paths: 1 to 20 files")
    commit, files = sources.repo_files(project, paths, branch)
    return _propose("attach_jira", {"key": key, "project": project, "branch": branch or sources.CODE[project][1], "commit": commit,
                                    "files": [{"path": p, "name": n, "kb": round(len(d) / 1024)}
                                              for (p, d), n in zip(files, attach_names([p for p, _ in files]))]}, why)


def t_propose_git(project, steps, base="", why=""):
    """git / gh commands that change things (branch, commit, cherry-pick, push, gh pr create/merge/comment …).
    Checked now, run only when the owner presses Apply."""
    if not sources.GIT_APPLY:
        raise ValueError("git changes are turned off here (WA_GIT_APPLY=0 in .env): read with git_read / gh_read only")
    steps = [shlex.join(s) for s in sources.git_steps(steps)]
    sources._repo(project)
    return _propose("git", {"project": project, "base": base or sources.CODE[project][1], "steps": steps}, why)


def t_list_notes():
    """Notes page (behind the note icon next to the bell): id, name, last change. Newest first."""
    return [{"id": n["id"], "title": n["title"] or (n["text"].strip().split("\n")[0][:80] or "(empty)"), "updated": n["updated"]}
            for n in notes.all_()]


def t_get_note(id):
    n = db.get_doc("note", id)[0]
    if not n:
        raise ValueError("no such note: use list_notes for ids")
    return n


def _note_ok(title, text):
    if not (text or "").strip() and not (title or "").strip():
        raise ValueError("a note needs a name or text")
    if len(text or "") > 200_000 or len((title or "").strip()) > 120:
        raise ValueError("note: name up to 120 characters, text up to 200000")


def t_propose_add_note(title, text, why=""):
    """A new page on Notes; made only when the owner presses Apply."""
    _note_ok(title, text)
    return _propose("add_note", {"title": title.strip(), "text": text}, why)


def t_propose_edit_note(id, text, title="", why=""):
    """Replace a note's text (and its name, if given); changed only on Apply."""
    cur = t_get_note(id)
    _note_ok(title or cur["title"], text)
    return _propose("edit_note", {"id": id, "title": (title or cur["title"]).strip(), "text": text, "from_title": cur["title"]}, why)


def t_propose_mark_done(id, why=""):
    return _propose("mark_done", {"id": _find_item(loops.load(), id)}, why)


def t_propose_update_project(name, fields, why=""):
    if name not in projects.NAMES or set(fields) - set(projects.FIELDS):
        raise ValueError(f"name one of {projects.NAMES}; fields only {projects.FIELDS}")
    return _propose("update_project", {"name": name, "fields": fields}, why)


S, I, O = {"type": "string"}, {"type": "integer"}, {"type": "object"}
TOOLS = {
    "today": (t_today, "Today's date and time.", {}),
    "search": (t_search, "Full-text search over loops, watches, Jira tasks, projects and drafts. Returns kind, id, snippet.",
               {"query": S, "limit": I}, ["query"]),
    "list_loops": (t_list_loops, f"List loops and watches. filter: one of {LOOP_FILTERS} ('ready' = open with a close msg written). kind: loop or watch.",
                   {"filter": S, "kind": S, "limit": I}),
    "dashboard_loop": (t_dashboard_loop, "Read one loop or watch LIVE from the BHA dashboard now (not the hourly copy): every field the dashboard has, plus its Income Board blocker row (blocked_by, unblock_date). Use it to check a recent write, e.g. one Genie just made. id: full id or the last 4 letters.",
                       {"id": S}, ["id"]),
    "get_loop": (t_get_loop, "Everything about one loop or watch: full id or the 4-letter short id (e.g. 6K79).", {"id": S}, ["id"]),
    "list_jira": (t_list_jira, "My Jira tasks. category: open, done, all, new (To Do), indeterminate (In Progress). project: a word to filter by, e.g. VFARM, rover, RAG, CRM.",
                  {"category": S, "project": S, "limit": I}),
    "get_project": (t_get_project, "A project's written summary (about, done, working, todo, blockers) and its repo's open PRs and recent merges. name: VFARM, VFARM EDGE or RAG.",
                    {"name": S}, ["name"]),
    "list_drafts": (t_list_drafts, "Section titles of a drafts tab (bha, jira or stacx), newest first.", {"tab": S}),
    "get_draft": (t_get_draft, "One draft section: tab and its number from list_drafts.", {"tab": S, "n": I}, ["tab", "n"]),
    "history": (t_history, "Past changes of one record. kind: item (loop/watch), jira, project, draft. id: its full id / key / tab.",
                {"kind": S, "id": S, "limit": I}, ["kind", "id"]),
    "slack_thread": (sources.slack_thread, "Read a Slack thread (BHA workspace): a loop's short id (e.g. 6K79) or a thread link. Slow (10-60 s).",
                     {"loop_or_url": S}, ["loop_or_url"]),
    "slack_channel": (sources.slack_channel, "Recent messages of a Slack channel (BHA workspace), by id (C0…) or name. Slow.",
                      {"channel": S}, ["channel"]),
    "jira_issue": (sources.jira_issue, "One Jira task in full, live from Jira: description, comments, attachments (file name, type, size, who, when), status, parent, labels. key like BHA-459.",
                   {"key": S}, ["key"]),
    "repo_log": (sources.repo_log, "Latest commits of a project's repo (develop branch). project: VFARM (bhavfarm), VFARM EDGE (vfarm-edge), RAG (bharag). path: limit to a folder or file.",
                 {"project": S, "n": I, "path": S}, ["project"]),
    "pr_view": (sources.pr_view, "One pull request in full: description, changed files, comments, reviews.", {"project": S, "number": I}, ["project", "number"]),
    "code_list": (sources.code_list, "List files and folders in a project's code (develop branch). path: folder, empty for the top.", {"project": S, "path": S}, ["project"]),
    "code_search": (sources.code_search, "Search a project's code (git grep, develop branch). pattern: a regular expression. path: limit to a folder.",
                    {"project": S, "pattern": S, "path": S}, ["project", "pattern"]),
    "read_file": (sources.read_file, "Read a file from a project's code (develop branch), with line numbers. start and lines pick a part (max 600 lines).",
                  {"project": S, "path": S, "start": I, "lines": I}, ["project", "path"]),
    "git_read": (sources.git_read, f"Any read-only git command on a project's clone, all branches fetched: {sorted(sources.GIT_READ)}. "
                 "args without the leading 'git', e.g. ['log','--oneline','-5','origin/feature_cooler'] or ['branch'-free: 'for-each-ref','refs/remotes']. Use origin/<branch> names.",
                 {"project": S, "args": {"type": "array", "items": S}}, ["project", "args"]),
    "gh_read": (sources.gh_read, "Read-only GitHub CLI on the project's repo: pr/issue/run/release/workflow list|view|diff|checks, repo view, search prs|commits, "
                "or 'api' GET (use {repo} in the path, e.g. ['api','repos/{repo}/branches']). args without the leading 'gh'.",
                {"project": S, "args": {"type": "array", "items": S}}, ["project", "args"]),
    "propose_git": (t_propose_git, "Queue git / gh commands that change things: create a branch, cherry-pick, commit, push, gh pr create / edit / "
                    "comment / merge, etc. They run in order, only after the owner presses Apply, in a fresh worktree at origin/<base> "
                    "(default develop) that is deleted after; stops at the first failing step. Each step is a full command line starting "
                    "with git or gh, e.g. 'git switch -c docs/x', 'git cherry-pick 60f1b52', 'git push -u origin docs/x', "
                    "'gh pr create --base develop --head docs/x --title \"…\" --body \"…\"'. No shell (no pipes, &&, files). "
                    "Commits can only come from git commands (cherry-pick, revert, merge, commit --allow-empty), not file edits.",
                    {"project": S, "steps": {"type": "array", "items": S}, "base": S, "why": S}, ["project", "steps"]),
    "propose_add_draft": (t_propose_add_draft, "Queue a new draft section (tab bha, jira or stacx) for the owner to apply. Title like 'BHA Evening Check-in - DD.MM.YYYY'.",
                          {"tab": S, "title": S, "body": S, "why": S}, ["tab", "title", "body"]),
    "propose_set_close_msg": (t_propose_set_close_msg, "Queue a close message for a loop or watch.", {"id": S, "text": S, "why": S}, ["id", "text"]),
    "propose_set_due": (t_propose_set_due, "Queue a new due date (YYYY-MM-DD, or empty to clear) for a loop or watch.", {"id": S, "due": S, "why": S}, ["id", "due"]),
    "propose_edit_loop": (t_propose_edit_loop, f"Queue changes to a loop's or watch's own fields: any of {EDITABLE} (how_to_close = the steps to close it, about = what it is, due = YYYY-MM-DD or empty, urgent = true/false).",
                          {"id": S, "fields": O, "why": S}, ["id", "fields"]),
    "jira_transitions": (sources.jira_transitions, "The statuses a Jira task can move to right now.", {"key": S}, ["key"]),
    "propose_move_jira": (t_propose_move_jira, "Queue moving a Jira task to another status (e.g. In Progress, Review, Done). Sent to Jira only when the owner presses Apply.",
                          {"key": S, "to": S, "why": S}, ["key", "to"]),
    "list_reminders": (t_list_reminders, "Kavin's own reminders (shown under the bell): text, at, repeat.", {"include_done": {"type": "boolean"}}),
    "propose_add_reminder": (t_propose_add_reminder, "Queue a reminder for the bell. at: YYYY-MM-DDTHH:MM local time (call `today` first for relative times like 'tomorrow 10am'). repeat: none or weekdays.",
                             {"text": S, "at": S, "repeat": S, "why": S}, ["text", "at"]),
    "jira_search": (sources.jira_search, "Read any Jira tasks by JQL, e.g. 'assignee = \"Madhan\" AND statusCategory != Done' or 'project = BHA AND duedate <= 7d'. Read only.",
                    {"jql": S, "limit": I}, ["jql"]),
    "jira_find_user": (sources.jira_find_user, "Find Jira people by name (to assign a task).", {"query": S}, ["query"]),
    "propose_create_jira": (t_propose_create_jira, "Queue creating a Jira task in project BHA. project (REQUIRED): VFARM, VFARM EDGE, RAG or CRM; it becomes the [TAG] at the start of the title and a label. type (REQUIRED): Implementation, Plan, Documentation, Review, Reporting, Fixing or Physical; added as a label. If project or type is not clear, ask Kavin first. assignee: 'me' or a person's name. due: YYYY-MM-DD. labels: list. parent: an epic or parent key. status: optional status to move it to right after creating (e.g. In Progress). Created only when the owner presses Apply.",
                            {"summary": S, "project": {"type": "string", "enum": list(PROJECT_TAGS)}, "type": {"type": "string", "enum": list(TASK_TYPES)},
                             "description": S, "due": S, "assignee": S,
                             "labels": {"type": "array", "items": S}, "parent": S, "status": S, "why": S},
                            ["summary", "project", "type"]),
    "propose_tag_jira": (t_propose_tag_jira, "Queue tagging an existing Jira task: project (title '[TAG] - title' + label) and/or type label (Implementation, Plan, Documentation, Review, Reporting, Fixing, Physical).",
                         {"key": S, "project": {"type": "string", "enum": list(PROJECT_TAGS)}, "type": {"type": "string", "enum": list(TASK_TYPES)}, "why": S}, ["key"]),
    "propose_jira_comment": (t_propose_jira_comment, "Queue one of the three required Jira comments (any order; for non-CRM, non-Physical tasks): kind 'repo' = 'Repo & Brach: <repo> / <branch>'; 'done' = 'What have done:' and the work; 'git' = git detail lines 'branch: <url>', 'commit: <url>', 'PR: <url>', 'PR merged: <yes/no>'. Not needed for Physical tasks. Posted only on Apply.",
                             {"key": S, "kind": {"type": "string", "enum": list(COMMENT_KINDS)}, "text": S, "why": S}, ["key", "kind", "text"]),
    "propose_attach_jira": (t_propose_attach_jira, "Queue attaching files from a project's repo to a Jira task. paths: files in the repo (e.g. docs/cooler/v1/x.svg). branch: the branch they are on (default: the project's usual branch). Check jira_issue first so files already attached are not added twice. Uploaded only when the owner presses Apply.",
                            {"key": S, "project": S, "paths": {"type": "array", "items": S}, "branch": S, "why": S}, ["key", "project", "paths"]),
    "list_notes": (t_list_notes, "Kavin's Notes pages (the note icon next to the bell): id, name, last change.", {}),
    "get_note": (t_get_note, "One Notes page in full: id from list_notes.", {"id": S}, ["id"]),
    "propose_add_note": (t_propose_add_note, "Queue a new page on Notes (one per topic or task, e.g. title 'BHA-562 - About and How to do'). Plain text; empty lines between parts. Made only when the owner presses Apply.",
                         {"title": S, "text": S, "why": S}, ["title", "text"]),
    "propose_edit_note": (t_propose_edit_note, "Queue replacing a Notes page's text (send the whole new text; read it with get_note first). title: new name, or empty to keep it.",
                          {"id": S, "text": S, "title": S, "why": S}, ["id", "text"]),
    "propose_mark_done": (t_propose_mark_done, "Queue marking a loop or watch Done in work asst (not on the dashboard).", {"id": S, "why": S}, ["id"]),
    "propose_update_project": (t_propose_update_project, "Queue new summary text for a project. fields: any of about, done, working, todo, blockers.",
                               {"name": S, "fields": O, "why": S}, ["name", "fields"]),
}


def tool_list():
    out = []
    for name, spec in TOOLS.items():
        props = spec[2]
        out.append({"name": name, "description": spec[1].replace("Kavin", config.get("WA_OWNER_NAME", "Kavin")),
                    "inputSchema": {"type": "object", "properties": props, "required": list(spec[3]) if len(spec) > 3 else []}})
    return out


def handle(msg):
    """One JSON-RPC request -> response dict, or None for a notification."""
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return None
    if method == "initialize":
        result = {"protocolVersion": (msg.get("params") or {}).get("protocolVersion", "2025-06-18"),
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "work-asst", "version": "1"}}
    elif method == "tools/list":
        result = {"tools": tool_list()}
    elif method == "tools/call":
        p = msg.get("params") or {}
        spec = TOOLS.get(p.get("name"))
        if not spec:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {p.get('name')}"}}
        try:
            text, err = json.dumps(spec[0](**(p.get("arguments") or {})), ensure_ascii=False, default=str), False
        except Exception as e:  # tell the model, do not crash the server
            text, err = f"{type(e).__name__}: {e}", True
        result = {"content": [{"type": "text", "text": text[:60000]}], "isError": err}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"no method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            out = handle(json.loads(line))
        except ValueError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
