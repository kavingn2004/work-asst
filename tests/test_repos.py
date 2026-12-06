"""repos: gh output parsing and keeping the last good copy. gh is faked."""
import json
import subprocess

from app import repos


def fake(ok=True):
    def run(cmd, **kw):
        if not ok:
            return subprocess.CompletedProcess(cmd, 1, "", "HTTP 401")
        state = cmd[cmd.index("--state") + 1]
        return subprocess.CompletedProcess(cmd, 0, json.dumps([{"number": 7, "title": f"{state} pr", "url": "u", "headRefName": "b",
                                                                "author": {"login": "me"}, "createdAt": "c", "mergedAt": None, "isDraft": False,
                                                                "commits": [{"authors": [{"login": "kavin-gn", "email": "x@y"}]}]}]), "")
    return run


def test_run_and_fail_closed(tmp_path):
    p = tmp_path / "w.db"
    assert repos.run(p, fake()) == 0
    d = repos.load(p)
    assert d["RAG"]["open"][0] == {"number": 7, "title": "open pr", "url": "u", "branch": "b", "author": "me",
                                   "created": "c", "merged": None, "draft": False, "committers": ["kavin-gn"], "mine": True}
    assert repos.run(p, fake(ok=False)) == 1
    d2 = repos.load(p)
    assert d2["RAG"]["open"][0]["title"] == "open pr" and d2["RAG"]["ok"] is False and "401" in d2["RAG"]["reason"]
