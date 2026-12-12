"""Live, read-only sources for WA Bot: Slack (debug Chrome), Jira issue detail (REST), repos and code (gh / git).

Every function runs one fixed command or request; nothing here writes anywhere. Inputs are checked so a value can
never become a command option or leave the repo (no leading "-", no "..").
"""
import base64
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from app import config, jira, loops, repos

HOME = Path.home()
# project -> (local clone, branch to read). The bot reads origin/<branch>, fetched at most every FETCH_EVERY seconds.
# Permanent clones only: Orca workspaces are deleted when their task ends, which broke the code tools.
BRANCH = config.get("WA_GIT_BRANCH", "develop")
CODE = {k: (Path(v).expanduser(), BRANCH) for k, v in config.items(
    "WA_CLONES", "VFARM=~/projects/bha/vfarm/bhavfarm, VFARM EDGE=~/projects/bha/vfarm-edge, RAG=~/projects/bha/bharag").items()}
FETCH_EVERY = int(config.get("WA_GIT_FETCH_EVERY", "1800"))
GIT_APPLY = config.on("WA_GIT_APPLY")  # off: the bot can still read git / gh, but cannot queue or run changes
MAX = 20000  # characters handed back per call


def _clip(text, n=MAX):
    return text if len(text) <= n else text[:n] + f"\n… [cut, {len(text) - n} more characters]"


def _safe(value, what):
    value = (value or "").strip()
    if value.startswith("-") or ".." in value.split("/") or "\x00" in value:
        raise ValueError(f"bad {what}: {value!r}")
    return value


def _repo(project, run=None):
    """The project's clone and usual branch, with origin/<branch> fetched at most every FETCH_EVERY seconds."""
    run = run or subprocess.run
    if project not in CODE:
        raise ValueError(f"project must be one of {list(CODE)}")
    repo, branch = CODE[project]
    if not (repo / ".git").exists():
        raise ValueError(f"no clone of {project} at {repo}; clone it there or fix CODE in app/sources.py")
    head = repo / ".git" / "FETCH_HEAD"
    if not head.exists() or time.time() - head.stat().st_mtime > FETCH_EVERY:
        run(["git", "-C", str(repo), "fetch", "-q", "origin", branch], capture_output=True, timeout=60)
    return repo, branch


def _git(project, *args, run=None, ok=(0,)):
    run = run or subprocess.run
    repo, branch = _repo(project, run)
    r = run(["git", "-C", str(repo), *[a.replace("{ref}", f"origin/{branch}") for a in args]],
            capture_output=True, text=True, timeout=60)
    if r.returncode not in ok and not r.stdout:
        raise ValueError((r.stderr or "git failed").strip()[:300])
    return r.stdout


# ---- code

def code_list(project, path=""):
    path = _safe(path, "path").strip("/")
    out = _git(project, "ls-tree", "--name-only", "{ref}" + (f":{path}" if path else ""))
    return {"project": project, "path": path or "/", "entries": out.split("\n")[:400]}


def code_search(project, pattern, path=""):
    path = _safe(path, "path")
    out = _git(project, "grep", "-n", "-I", "--max-count=20", "-e", pattern, "{ref}", "--", path or ".", ok=(0, 1))  # 1 = no match
    lines = [l.split(":", 1)[1] if l.startswith("origin/") else l for l in out.split("\n") if l]
    return {"project": project, "matches": len(lines), "lines": lines[:200]}


def read_file(project, path, start=1, lines=200):
    path = _safe(path, "path").lstrip("/")
    text = _git(project, "show", f"{{ref}}:{path}")
    rows = text.split("\n")
    start = max(1, int(start))
    part = rows[start - 1:start - 1 + min(int(lines), 600)]
    return {"project": project, "path": path, "total_lines": len(rows), "from": start,
            "text": _clip("\n".join(f"{start + i}: {l}" for i, l in enumerate(part)))}


ATTACH_MAX = 10 * 1024 * 1024  # per file; Jira's own limit is higher, this keeps a slip (a build folder) out


def repo_files(project, paths, branch="", commit=""):
    """Files of a project's repo as bytes, for Jira attachments: at origin/<branch> (fetched now; default: the project's
    usual branch), or at `commit` once pinned. Returns (commit, [(path, bytes)]). ValueError if a file is missing."""
    if project not in CODE:
        raise ValueError(f"project must be one of {list(CODE)}")
    repo = str(CODE[project][0])
    if not commit:
        branch = _safe(branch or CODE[project][1], "branch")
        if subprocess.run(["git", "-C", repo, "fetch", "-q", "origin", branch], capture_output=True, timeout=60).returncode:
            raise ValueError(f"no branch {branch!r} on origin")
        commit = subprocess.run(["git", "-C", repo, "rev-parse", "FETCH_HEAD"], capture_output=True, text=True, timeout=60).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("bad commit")
    out = []
    for path in paths:
        path = _safe(path, "path").lstrip("/")
        r = subprocess.run(["git", "-C", repo, "show", f"{commit}:{path}"], capture_output=True, timeout=60)
        if r.returncode:
            raise ValueError(f"{path}: not in {branch or commit[:8]}")
        if len(r.stdout) > ATTACH_MAX:
            raise ValueError(f"{path}: over {ATTACH_MAX // 1024 // 1024} MB")
        out.append((path, r.stdout))
    return commit, out


def repo_log(project, n=20, path=""):
    path = _safe(path, "path")
    out = _git(project, "log", "{ref}", f"-n{min(int(n), 100)}", "--date=short", "--format=%h %ad %an: %s", "--", path or ".")
    return {"project": project, "commits": out.strip().split("\n")}


def pr_view(project, number, run=None):
    run = run or subprocess.run
    repo = repos.REPOS.get(project)
    if not repo:
        raise ValueError(f"project must be one of {list(repos.REPOS)}")
    r = run(["gh", "pr", "view", str(int(number)), "-R", repo, "--json",
             "number,title,state,author,body,url,headRefName,baseRefName,createdAt,mergedAt,files,comments,reviews"],
            capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise ValueError((r.stderr or "gh failed").strip()[:300])
    d = json.loads(r.stdout)
    d["files"] = [f"{f['path']} (+{f['additions']} -{f['deletions']})" for f in d.get("files", [])][:100]
    d["comments"] = [f"{(c.get('author') or {}).get('login')}: {c.get('body', '')[:800]}" for c in d.get("comments", [])][-15:]
    d["reviews"] = [f"{(c.get('author') or {}).get('login')} {c.get('state')}: {c.get('body', '')[:500]}" for c in d.get("reviews", [])][-10:]
    d["body"] = _clip(d.get("body") or "", 8000)
    return d


# ---- git / gh: any read now (git_read, gh_read); any change only on Apply (git_run, in a throwaway worktree)

GIT_READ = {"log", "show", "diff", "status", "ls-tree", "ls-files", "grep", "blame", "rev-parse", "rev-list", "merge-base",
            "cat-file", "describe", "shortlog", "for-each-ref", "ls-remote", "cherry", "range-diff", "name-rev"}
# options that would write a file, run a program or leave the clone
_BAD_OPT = ("--output", "-O", "--open-files-in-pager", "--ext-diff", "--exec", "-C", "--git-dir", "--work-tree", "-c")
GH_READ = {("pr", "list"), ("pr", "view"), ("pr", "diff"), ("pr", "checks"), ("pr", "status"), ("issue", "list"),
           ("issue", "view"), ("run", "list"), ("run", "view"), ("release", "list"), ("release", "view"),
           ("repo", "view"), ("workflow", "list"), ("workflow", "view"), ("search", "prs"), ("search", "commits")}
_GH_WRITE_OPT = ("-X", "--method", "-f", "-F", "--field", "--raw-field", "--input")


def _args(args):
    if isinstance(args, str):
        args = shlex.split(args)
    if not isinstance(args, list) or not args or not all(isinstance(a, str) for a in args):
        raise ValueError("args: a list of strings (or one command line), without the leading git / gh")
    return args


def _opt_bad(args, bad):
    return next((a for a in args if a.split("=", 1)[0] in bad), None)


def git_read(project, args):
    """Any read-only git command on the project's clone (fetched), e.g. ['log','--oneline','origin/feature_x','-5']."""
    args = _args(args)
    if args[0] not in GIT_READ:
        raise ValueError(f"git_read runs only {sorted(GIT_READ)}; changes go through propose_git")
    if b := _opt_bad(args, _BAD_OPT):
        raise ValueError(f"option {b} is not allowed here")
    repo, _ = _repo(project)
    subprocess.run(["git", "-C", str(repo), "fetch", "-q", "--prune", "origin"], capture_output=True, timeout=120)
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60)
    return {"exit": r.returncode, "out": _clip(r.stdout), "err": r.stderr.strip()[:2000]}


def gh_read(project, args):
    """Read-only gh on the project's GitHub repo: pr/issue/run/release/repo/workflow list|view|diff|checks, search,
    or `api` GET calls."""
    args = _args(args)
    repo = repos.REPOS.get(project)
    if not repo:
        raise ValueError(f"project must be one of {list(repos.REPOS)}")
    if args[0] == "api":
        if b := _opt_bad(args, _GH_WRITE_OPT):
            raise ValueError(f"gh api {b} can change things; use propose_git")
        cmd = ["gh", *[a.replace("{repo}", repo) for a in args]]
    elif tuple(args[:2]) in GH_READ:
        cmd = ["gh", *args] + ([] if args[0] == "search" or _opt_bad(args, ("-R", "--repo")) else ["-R", repo])
    else:
        raise ValueError(f"gh_read runs only {sorted(' '.join(p) for p in GH_READ)} and api GET; changes go through propose_git")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    return {"exit": r.returncode, "out": _clip(r.stdout), "err": r.stderr.strip()[:2000]}


def git_steps(steps):
    """Checks a list of commands for git_run: each a list (or one line) starting with git or gh."""
    if not isinstance(steps, list) or not 1 <= len(steps) <= 20:
        raise ValueError("steps: 1 to 20 commands")
    out = []
    for s in steps:
        s = _args(s)
        if s[0] not in ("git", "gh") or len(s) < 2:
            raise ValueError(f"each step starts with git or gh: {s}")
        if s[0] == "git" and (b := _opt_bad(s[1:2], ("-C", "--git-dir", "--work-tree"))):
            raise ValueError(f"{b} would leave the worktree")
        out.append(s)
    return out


def git_run(project, steps, base=""):
    """Runs the steps one by one in a new worktree of the project at origin/<base> (detached); stops at the first
    failure. The worktree is removed after, so only what was pushed or sent to GitHub stays."""
    if not GIT_APPLY:
        raise ValueError("git changes are turned off here (WA_GIT_APPLY=0 in .env)")
    steps = git_steps(steps)
    repo, branch = _repo(project)
    base = _safe(base or branch, "base")
    subprocess.run(["git", "-C", str(repo), "fetch", "-q", "origin"], capture_output=True, timeout=120)
    wt = Path(tempfile.mkdtemp(prefix="wa-git-"))
    done = []
    try:
        r = subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "--detach", str(wt), f"origin/{base}"],
                           capture_output=True, text=True, timeout=120)
        if r.returncode:
            raise ValueError((r.stderr or "worktree failed").strip()[:300])
        for s in steps:
            r = subprocess.run(s, cwd=wt, capture_output=True, text=True, timeout=300)
            done.append({"cmd": shlex.join(s), "exit": r.returncode, "out": (r.stdout + r.stderr).strip()[-3000:]})
            if r.returncode:
                break
    finally:
        subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(wt)], capture_output=True, timeout=60)
        shutil.rmtree(wt, ignore_errors=True)
    return {"steps": done, "ok": bool(done) and done[-1]["exit"] == 0 and len(done) == len(steps)}


# ---- Jira

def adf_text(node):
    """Plain text from Jira's rich-text (Atlassian Document Format)."""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    if node.get("type") == "text":
        return node.get("text", "")
    if node.get("type") in ("hardBreak",):
        return "\n"
    inner = "".join(adf_text(c) for c in node.get("content") or [])
    if node.get("type") in ("paragraph", "heading", "codeBlock", "blockquote"):
        return inner + "\n"
    if node.get("type") == "listItem":
        return "- " + inner
    if node.get("type") == "mention":
        return "@" + (node.get("attrs") or {}).get("text", "").lstrip("@")
    return inner


def _key(key):
    key = (key or "").strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9]+-\d+", key):
        raise ValueError("key looks like BHA-459")
    return key


def _jira(path, body=None, opener=urllib.request.urlopen, method=None):
    """One Jira REST call with the saved login. GET unless a body is given (then POST, or `method`, e.g. PUT)."""
    env = jira.read_env()
    if not env.get("JIRA_TOKEN"):
        raise ValueError("Jira is not connected (no key saved)")
    auth = base64.b64encode(f"{env['JIRA_EMAIL']}:{env['JIRA_TOKEN']}".encode()).decode()
    req = urllib.request.Request(f"{env['JIRA_SITE'].rstrip('/')}/rest/api/3/{path}",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Basic {auth}", "Accept": "application/json",
                                          "Content-Type": "application/json"}, method=method or ("POST" if body is not None else "GET"))
    try:
        with opener(req, timeout=20) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:  # say what Jira objected to, not just "400 Bad Request"
        try:
            d = json.loads(e.read() or b"{}")
            why = "; ".join([*d.get("errorMessages", []), *(f"{k}: {v}" for k, v in (d.get("errors") or {}).items())])
        except ValueError:
            why = ""
        raise ValueError(f"Jira refused ({e.code}): {why or e.reason}") from None
    return json.loads(raw) if raw else {}


def jira_transitions(key, opener=urllib.request.urlopen):
    """Where a task can move from its current status: [{id, name, to}]."""
    d = _jira(f"issue/{_key(key)}/transitions", opener=opener)
    return [{"id": t["id"], "name": t["name"], "to": (t.get("to") or {}).get("name")} for t in d.get("transitions", [])]


def jira_move(key, to, opener=urllib.request.urlopen):
    """Move a task to the status named `to` (or a transition of that name). Only called from an applied proposal."""
    hits = [t for t in jira_transitions(key, opener) if to.lower() in ((t["to"] or "").lower(), t["name"].lower())]
    if not hits:
        raise ValueError(f"{key} cannot move to {to!r} from its current status")
    _jira(f"issue/{_key(key)}/transitions", {"transition": {"id": hits[0]["id"]}}, opener)
    return hits[0]


def jira_attach(key, name, data, mime="application/octet-stream", opener=urllib.request.urlopen):
    """Upload one file to a Jira task. Called only after the owner confirms on the page."""
    env = jira.read_env()
    if not env.get("JIRA_TOKEN"):
        raise ValueError("Jira is not connected (no key saved)")
    auth = base64.b64encode(f"{env['JIRA_EMAIL']}:{env['JIRA_TOKEN']}".encode()).decode()
    boundary = "wa" + base64.b16encode(os.urandom(8)).decode()
    safe = re.sub(r'["\r\n]', "_", name)
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{safe}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(f"{env['JIRA_SITE'].rstrip('/')}/rest/api/3/issue/{_key(key)}/attachments", data=body,
                                 method="POST", headers={"Authorization": f"Basic {auth}", "Accept": "application/json",
                                                         "X-Atlassian-Token": "no-check",
                                                         "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with opener(req, timeout=60) as r:
        out = json.loads(r.read() or b"[]")
    return [{"file": a.get("filename"), "kb": round((a.get("size") or 0) / 1024)} for a in out]


def adf_doc(text):
    """Plain text -> Jira rich text: one paragraph per line, empty lines kept as breaks between paragraphs."""
    paras = [{"type": "paragraph", "content": [{"type": "text", "text": line}]} if line.strip() else {"type": "paragraph", "content": []}
             for line in (text or "").strip().split("\n")]
    return {"type": "doc", "version": 1, "content": paras or [{"type": "paragraph", "content": []}]}


def jira_find_user(query, opener=urllib.request.urlopen):
    """Active Jira people matching a name: [{account_id, name}]."""
    q = urllib.parse.urlencode({"query": (query or "").strip()[:80], "maxResults": "10"})
    return [{"account_id": u["accountId"], "name": u.get("displayName")} for u in _jira(f"user/search?{q}", opener=opener)
            if u.get("active") and u.get("accountType") == "atlassian"]


def jira_myself(opener=urllib.request.urlopen):
    me = _jira("myself", opener=opener)
    return {"account_id": me["accountId"], "name": me.get("displayName")}


def jira_search(jql, limit=30, opener=urllib.request.urlopen):
    """Read any tasks by JQL (e.g. assignee = "Madhan" AND statusCategory != Done). Read only."""
    q = urllib.parse.urlencode({"jql": (jql or "").strip()[:500], "maxResults": str(min(int(limit), 100)),
                                "fields": "summary,status,assignee,duedate,updated,parent,labels"})
    d = _jira(f"search/jql?{q}", opener=opener)
    return [{"key": i["key"], "summary": i["fields"].get("summary"), "status": (i["fields"].get("status") or {}).get("name"),
             "assignee": (i["fields"].get("assignee") or {}).get("displayName"), "due": i["fields"].get("duedate"),
             "updated": (i["fields"].get("updated") or "")[:16], "parent": ((i["fields"].get("parent") or {}).get("fields") or {}).get("summary")}
            for i in d.get("issues", [])]


def jira_create(project, summary, description="", due=None, assignee_id=None, labels=(), parent=None, issuetype="Task",
                opener=urllib.request.urlopen):
    """Create one task. Called only from an applied proposal. Returns the new key."""
    if not (summary or "").strip():
        raise ValueError("summary needed")
    fields = {"project": {"key": project}, "summary": summary.strip()[:250], "issuetype": {"name": issuetype},
              "description": adf_doc(description)}
    if due:
        fields["duedate"] = due
    if assignee_id:
        fields["assignee"] = {"accountId": assignee_id}
    if labels:
        fields["labels"] = [re.sub(r"\s+", "-", str(l))[:50] for l in labels]
    if parent:
        fields["parent"] = {"key": _key(parent)}
        # Under an Epic a Task is right; under a Task or Story Jira only takes the project's sub-task type
        level = ((_jira(f"issue/{_key(parent)}?fields=issuetype", opener=opener).get("fields") or {}).get("issuetype") or {}).get("hierarchyLevel", 0)
        if level < 1 and issuetype == "Task":
            meta = _jira(f"issue/createmeta/{project}/issuetypes", opener=opener)
            sub = next((t["name"] for t in meta.get("issueTypes") or meta.get("values") or [] if t.get("subtask")), None)
            if not sub:
                raise ValueError(f"project {project} has no sub-task type, so {parent} cannot have child tasks")
            fields["issuetype"] = {"name": sub}
    return _jira("issue", {"fields": fields}, opener)["key"]


def jira_edit(key, summary=None, add_labels=(), opener=urllib.request.urlopen):
    """Change a task's title and/or add labels. Called only from an applied proposal."""
    body = {}
    if summary:
        body["fields"] = {"summary": summary.strip()[:250]}
    if add_labels:
        body["update"] = {"labels": [{"add": l} for l in add_labels]}
    if not body:
        raise ValueError("nothing to change")
    _jira(f"issue/{_key(key)}", body, opener, method="PUT")


def jira_comment(key, text, opener=urllib.request.urlopen):
    """Post one comment. Called only from an applied proposal."""
    _jira(f"issue/{_key(key)}/comment", {"body": adf_doc(text)}, opener)


def jira_issue(key, opener=urllib.request.urlopen):
    key = _key(key)
    q = urllib.parse.urlencode({"fields": "summary,status,description,comment,duedate,parent,labels,created,updated,resolutiondate,assignee,attachment"})
    f = _jira(f"issue/{key}?{q}", opener=opener)["fields"]
    comments = (f.get("comment") or {}).get("comments", [])
    return {"key": key, "summary": f.get("summary"), "status": (f.get("status") or {}).get("name"),
            "assignee": (f.get("assignee") or {}).get("displayName"), "due": f.get("duedate"),
            "parent": ((f.get("parent") or {}).get("fields") or {}).get("summary"), "labels": f.get("labels"),
            "created": f.get("created"), "updated": f.get("updated"), "resolved": f.get("resolutiondate"),
            "description": _clip(adf_text(f.get("description")).strip(), 8000),
            # files attached to the task (screenshots, PDFs …): metadata and a link, not the file itself
            "attachments": [{"file": a.get("filename"), "type": a.get("mimeType"), "kb": round((a.get("size") or 0) / 1024),
                             "by": (a.get("author") or {}).get("displayName"), "added": (a.get("created") or "")[:16],
                             "link": a.get("content")} for a in f.get("attachment") or []],
            "comments": [f"{(c.get('author') or {}).get('displayName')} {c.get('created', '')[:16]}: {_clip(adf_text(c.get('body')).strip(), 1500)}"
                         for c in comments][-15:]}


# ---- Slack (read through the debug-port Chrome that is signed in to BHA Slack)

def _tab():
    from app import slack
    try:
        return slack.Tab()
    except OSError:
        raise ValueError(f"the debug Chrome is not running ({slack.CDP}). Start it: scripts/start-chrome.sh "
                         "(it also starts by itself at login)") from None


PANE = "(document.querySelector('[data-qa=\"message_pane\"]')||document.querySelector('.p-message_pane')||{}).innerText||''"


def slack_thread(loop_or_url):
    from app import slack
    v = loop_or_url.strip()
    if not v.startswith("https://"):
        data = loops.load()["items"]
        hits = [i for i in data.values() if i["id"] == v or loops.short_id(i["id"]).upper() == v.upper()]
        if not hits or not hits[0].get("slack"):
            raise ValueError(f"no Slack thread known for {v!r}")
        v = hits[0]["slack"]
    url = slack.convo_url(v)
    if not url:
        raise ValueError("not a Slack thread link (…slack.com/archives/C…/p…)")
    tab = _tab()
    try:
        text = tab.thread_text(url)
    finally:
        tab.close()
    if not text:
        raise ValueError("the thread did not load (is BHA Slack signed in, in the debug Chrome?)")
    return {"url": v, "text": _clip(text)}


def slack_channel(channel):
    from app import slack
    channel = _safe(channel, "channel").lstrip("#")
    if not re.fullmatch(r"[A-Za-z0-9._-]{2,80}", channel):
        raise ValueError("channel: an id like C0123456789 or a channel name")
    tab = _tab()
    try:
        tab.call("Page.navigate", url=f"{slack.WORKSPACE}/messages/{channel}")
        text = ""
        for _ in range(25):
            time.sleep(1.5)
            text = tab.call("Runtime.evaluate", expression=PANE, returnByValue=True).get("result", {}).get("value") or ""
            if len(text) > 500:
                time.sleep(2)
                text = tab.call("Runtime.evaluate", expression=PANE, returnByValue=True)["result"]["value"]
                break
    finally:
        tab.close()
    if not text:
        raise ValueError("the channel did not load (name right? BHA Slack signed in, in the debug Chrome?)")
    return {"channel": channel, "recent": _clip(text[-MAX:])}
