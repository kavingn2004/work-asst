"""My Jira tasks into data/work.db (kind "jira"), straight from the Jira Cloud REST API. Read only (GET).

Needs .env in the project root (never committed), written by the owner:
    JIRA_SITE=https://stacx24team.atlassian.net
    JIRA_EMAIL=<your Atlassian login email>
    JIRA_TOKEN=<API token from id.atlassian.com/manage-profile/security/api-tokens>
Optional: JIRA_JQL (default: every issue assigned to me, newest first).
Run by the hourly timer, or by hand:  python3 -m app.jira
"""
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from app import db

ROOT = Path(__file__).resolve().parent.parent
ENV = Path(os.environ.get("WA_ENV", ROOT / ".env"))
JIRA = None  # the database file (None: data/work.db)
JQL = "assignee = currentUser() ORDER BY updated DESC"
FIELDS = "summary,status,priority,duedate,created,updated,project,issuetype,resolutiondate,labels,parent,comment,assignee,reporter"


class JiraError(Exception):
    pass


def read_env(path=ENV):
    """KEY=value lines; # comments. Values from the real environment win."""
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    out.update({k: v for k, v in os.environ.items() if k.startswith("JIRA_")})
    return out


SITE_RE = __import__("re").compile(r"https://[a-z0-9-]+\.atlassian\.net")


def save_login(site, email, token, path=ENV):
    """Write JIRA_SITE/EMAIL/TOKEN into .env (other lines kept), readable only by the owner. Raises ValueError."""
    site = (site or "").strip().rstrip("/")
    email, token = (email or "").strip(), (token or "").strip()
    if not SITE_RE.fullmatch(site):
        raise ValueError("site must look like https://<name>.atlassian.net")
    if "@" not in email or any(c in email for c in "\r\n ") or len(email) > 200:
        raise ValueError("email looks wrong")
    if not token or any(c in token for c in "\r\n ") or len(token) > 1000:
        raise ValueError("token looks wrong")
    keep = [l for l in (path.read_text().splitlines() if path.exists() else [])
            if l.split("=", 1)[0].strip() not in ("JIRA_SITE", "JIRA_EMAIL", "JIRA_TOKEN")]
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(keep + [f"JIRA_SITE={site}", f"JIRA_EMAIL={email}", f"JIRA_TOKEN={token}"]) + "\n")
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def login_status(path=ENV):
    """What the page may show: site and email, and only whether a token is set (never the token)."""
    e = read_env(path)
    return {"site": e.get("JIRA_SITE") or "https://stacx24team.atlassian.net", "email": e.get("JIRA_EMAIL") or "",
            "token_set": bool(e.get("JIRA_TOKEN"))}


# Task kinds (one is required as a label) and the three comments a task needs (any order; not CRM or Physical).
TYPES = ("implementation", "plan", "documentation", "review", "reporting", "fixing", "physical")
STEPS = {
    "repo": re.compile(r"\brepo\b.{0,40}\b(branch|brach)\b|\b(branch|brach)\b.{0,40}\brepo\b", re.I | re.S),
    "done": re.compile(r"\bwhat\s*(have|has|got|was|is|i)?\s*(been\s*)?(done|moved)\b|\bwork\s+done\b|^\W*done\s*:", re.I | re.M),
    "git": re.compile(r"\bcommit\s*:.*\b(branch|pr)\s*:|\b(branch|pr)\s*:.*\bcommit\s*:|github\.com/\S+/commit/", re.I | re.S),
}


def _flat(node):
    """Plain text of Jira rich text (enough to spot the three comment kinds)."""
    if isinstance(node, dict):
        if node.get("type") == "text":
            return node.get("text", "")
        sep = "\n" if node.get("type") in ("paragraph", "heading", "listItem", "codeBlock", "hardBreak") else ""
        return "".join(_flat(c) for c in node.get("content") or []) + sep
    return node if isinstance(node, str) else ""


def checks(comments):
    """When each required comment first appears: {"repo": iso|None, "done": .., "git": ..} and whether they came in order."""
    found = {k: None for k in STEPS}
    for c in sorted(comments or [], key=lambda c: c.get("created") or ""):
        text = _flat(c.get("body"))
        for k, rx in STEPS.items():
            if found[k] is None and rx.search(text):
                found[k] = (c.get("created") or "")[:16]
    times = [found[k] for k in STEPS if found[k]]
    return found, times == sorted(times)


def normalise(issue, site):
    f = issue.get("fields") or {}
    st = f.get("status") or {}
    return {"key": issue["key"], "summary": f.get("summary") or "", "status": st.get("name") or "",
            # Jira's own three buckets: new (To Do), indeterminate (In Progress, Review…), done
            "category": (st.get("statusCategory") or {}).get("key") or "new",
            "priority": (f.get("priority") or {}).get("name"), "type": (f.get("issuetype") or {}).get("name"),
            "project": (f.get("project") or {}).get("key"), "project_name": (f.get("project") or {}).get("name"),
            "labels": f.get("labels") or [], "parent": ((f.get("parent") or {}).get("fields") or {}).get("summary"),
            "types": [l for l in (f.get("labels") or []) if l.lower() in TYPES],
            "assignee": (f.get("assignee") or {}).get("displayName"), "reporter": (f.get("reporter") or {}).get("displayName"),
            **dict(zip(("steps", "in_order"), checks((f.get("comment") or {}).get("comments")))),
            "due": f.get("duedate"),
            "created": f.get("created"), "updated": f.get("updated"), "resolved": f.get("resolutiondate"),
            "url": f"{site}/browse/{issue['key']}"}


def fetch(env, timeout=20, jql=None):
    site = (env.get("JIRA_SITE") or "").rstrip("/")
    if not (site.startswith("https://") and env.get("JIRA_EMAIL") and env.get("JIRA_TOKEN")):
        raise JiraError("Jira not set up: put JIRA_SITE, JIRA_EMAIL and JIRA_TOKEN in .env")
    auth = base64.b64encode(f"{env['JIRA_EMAIL']}:{env['JIRA_TOKEN']}".encode()).decode()
    issues, token = [], None
    for _ in range(20):  # 100 a page; 2,000 tasks is plenty
        q = {"jql": jql or env.get("JIRA_JQL") or JQL, "fields": FIELDS, "maxResults": "100"}
        if token:
            q["nextPageToken"] = token
        req = urllib.request.Request(f"{site}/rest/api/3/search/jql?{urllib.parse.urlencode(q)}",
                                     headers={"Authorization": f"Basic {auth}", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = json.load(r)
        except urllib.error.HTTPError as e:
            raise JiraError("Jira login refused: check JIRA_EMAIL and JIRA_TOKEN" if e.code in (401, 403)
                            else f"HTTP {e.code} from Jira") from None
        except (urllib.error.URLError, TimeoutError) as e:
            raise JiraError(f"Jira not reachable: {getattr(e, 'reason', e)}") from None
        except ValueError:
            raise JiraError("not JSON from Jira") from None
        issues += [normalise(i, site) for i in body.get("issues", [])]
        token = body.get("nextPageToken")
        if body.get("isLast", True) or not token:
            break
    return issues


# "Given to team": tasks Kavin created that someone else works on. Kept apart (kind jira_team) so his own counts and
# Work score only use tasks assigned to him.
TEAM_JQL = "reporter = currentUser() AND assignee != currentUser() ORDER BY updated DESC"


def load(path=None):
    with db.reader(path):
        by_updated = lambda kind: sorted(db.get_all(kind, path).values(), key=lambda i: i.get("updated") or "", reverse=True)  # noqa: E731
        return {"meta": {"last_pull": db.get_meta("jira_last_pull", None, path)}, "issues": by_updated("jira"),
                "team": by_updated("jira_team")}


def run(path=None, env=None, now=None):
    """Fail closed: on any error the old tasks stay and the reason is recorded. Exit code."""
    at = now or datetime.now().astimezone().isoformat(timespec="seconds")
    env = env if env is not None else read_env()
    try:
        issues = fetch(env)  # network first, outside the write lock
        team = fetch(env, jql=TEAM_JQL)
        last, code = {"at": at, "ok": True, "reason": "", "issues": len(issues), "team": len(team)}, 0
    except JiraError as e:
        issues, team, last, code = None, None, {"at": at, "ok": False, "reason": str(e)}, 1
    with db.tx(path):
        if issues is not None:
            db.put_all("jira", {i["key"]: i for i in issues}, path)
            db.put_all("jira_team", {i["key"]: i for i in team}, path)
        db.put_meta("jira_last_pull", last, path)
    print(json.dumps(last))
    return code


if __name__ == "__main__":
    sys.exit(run())
