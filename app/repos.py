"""Open and recently merged pull requests of each project's repo into data/work.db (kind "repo"), through the gh CLI. Read only.

Run by the hourly timer, or by hand:  python3 -m app.repos
"""
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from app import config, db

ROOT = Path(__file__).resolve().parent.parent
# Project = GitHub repo. These are the projects: each gets a page, a summary and the bot's code / git tools.
REPOS = config.items("WA_REPOS", "VFARM=bhanetworkgh/bhavfarm, VFARM EDGE=bhanetworkgh/vfarm-edge, RAG=bhanetworkgh/bharag")
FIELDS = "number,title,url,headRefName,author,createdAt,mergedAt,isDraft,commits"
# The owner's own commit identities. A shared GitHub account used by teammates too must not be listed.
MINE_LOGINS = set(config.words("WA_GIT_LOGINS", "kavin-gn, kavingn2004"))
MINE_EMAIL_PREFIXES = config.words("WA_GIT_EMAIL_PREFIXES", "kavin, kavingn")


# How a Jira task (or loop) is put under a project, from words in its title / labels / epic: first match wins.
# Projects here without a repo (CRM) are Jira-only.
WORDS = config.items("WA_PROJECT_WORDS", r"CRM=\b(crm|hubspot)\b, VFARM EDGE=\b(edge|rover|arm|pcb|pi|uno|esp32|rack|relay|sensors?|"
                     r"wiring|wired|solder|firmware|motor|servo|camera|cam|nft|pump|valve|plumbing|hardware|robotic|cad|3d|print)\b, "
                     r"VFARM=vfarm, RAG=\b(bharag\d?|rag)\b")


def slug(name):
    """'VFARM EDGE' -> 'vfarm-edge': its page address and Jira label."""
    return "-".join(name.lower().split())


def fill(text):
    """The bot's texts name the projects as {PROJECTS}, {JIRA_PROJECTS} and {REPOS}; filled from .env."""
    def either(ns):
        ns = list(ns)
        return ", ".join(ns[:-1]) + f" or {ns[-1]}" if len(ns) > 1 else "".join(ns)
    return (text.replace("{PROJECTS}", either(REPOS)).replace("{JIRA_PROJECTS}", either(dict.fromkeys([*REPOS, *WORDS])))
            .replace("{REPOS}", ", ".join(f"{n} = {r.split('/')[-1]}" for n, r in REPOS.items())))


def prs(repo, state, limit, run=subprocess.run):
    r = run(["gh", "pr", "list", "-R", repo, "--state", state, "--limit", str(limit), "--json", FIELDS],
            capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError((r.stderr or "gh failed").strip()[:200])
    out = []
    for p in json.loads(r.stdout):
        people = [a for c in p.get("commits") or [] for a in c.get("authors") or []]
        out.append({"number": p["number"], "title": p["title"], "url": p["url"], "branch": p["headRefName"],
                    "author": (p.get("author") or {}).get("login"), "created": p.get("createdAt"), "merged": p.get("mergedAt"),
                    "draft": p.get("isDraft", False),
                    "committers": sorted({a.get("login") or a.get("name") or "" for a in people} - {""}),
                    "mine": any((a.get("login") or "").lower() in MINE_LOGINS or
                                (a.get("email") or "").lower().startswith(MINE_EMAIL_PREFIXES) for a in people)})
    return out


def load(path=None):
    return db.get_all("repo", path)


def run(path=None, run_cmd=subprocess.run, now=None):
    at = now or datetime.now().astimezone().isoformat(timespec="seconds")
    old, out, code = load(path), {}, 0
    for project, repo in REPOS.items():
        try:
            out[project] = {"repo": repo, "open": prs(repo, "open", 20, run_cmd), "merged": prs(repo, "merged", 10, run_cmd),
                            "at": at, "ok": True, "reason": ""}
        except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as e:  # keep the last good copy
            out[project] = {**old.get(project, {"repo": repo, "open": [], "merged": []}), "at": at, "ok": False, "reason": str(e)}
            code = 1
    db.put_all("repo", out, path)
    print(json.dumps({p: {"ok": v["ok"], "open": len(v["open"]), "merged": len(v["merged"])} for p, v in out.items()}))
    return code


if __name__ == "__main__":
    sys.exit(run())
