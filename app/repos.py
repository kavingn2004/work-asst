"""Open and recently merged pull requests of each project's repo into data/work.db (kind "repo"), through the gh CLI. Read only.

Run by the hourly timer, or by hand:  python3 -m app.repos
"""
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from app import db

ROOT = Path(__file__).resolve().parent.parent
REPOS = {"VFARM": "bhanetworkgh/bhavfarm", "VFARM EDGE": "bhanetworkgh/vfarm-edge", "RAG": "bhanetworkgh/bharag"}
FIELDS = "number,title,url,headRefName,author,createdAt,mergedAt,isDraft"


def prs(repo, state, limit, run=subprocess.run):
    r = run(["gh", "pr", "list", "-R", repo, "--state", state, "--limit", str(limit), "--json", FIELDS],
            capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError((r.stderr or "gh failed").strip()[:200])
    return [{"number": p["number"], "title": p["title"], "url": p["url"], "branch": p["headRefName"],
             "author": (p.get("author") or {}).get("login"), "created": p.get("createdAt"), "merged": p.get("mergedAt"),
             "draft": p.get("isDraft", False)} for p in json.loads(r.stdout)]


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
