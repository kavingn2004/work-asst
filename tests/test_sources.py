"""Live sources for WA Bot: input checks, git/gh commands and Jira text. Everything external is faked."""
import io
import json
import subprocess

import pytest

from app import sources


def test_paths_and_options_cannot_escape():
    for bad in ("../etc/passwd", "a/../../x", "--output=/tmp/x", "-n"):
        with pytest.raises(ValueError):
            sources._safe(bad, "path")
    assert sources._safe("pi2/arm/touch_angles.py", "path") == "pi2/arm/touch_angles.py"


def test_git_commands_are_fixed_and_read_only(monkeypatch, tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "FETCH_HEAD").write_text("x")  # fresh: no fetch
    monkeypatch.setitem(sources.CODE, "RAG", (tmp_path, "develop"))
    calls = []
    def run(cmd, **kw):
        calls.append(cmd)
        out = "origin/develop:src/a.py:3:SNAP = 1\n" if "grep" in cmd else "line1\nline2\nline3\n"
        return subprocess.CompletedProcess(cmd, 1 if "nothing" in cmd else 0, "" if "nothing" in cmd else out, "")
    monkeypatch.setattr(sources.subprocess, "run", run)
    assert sources.code_search("RAG", "SNAP")["lines"] == ["src/a.py:3:SNAP = 1"]
    assert calls[-1][3:7] == ["grep", "-n", "-I", "--max-count=20"] and calls[-1][7:9] == ["-e", "SNAP"]
    assert sources.code_search("RAG", "nothing")["matches"] == 0        # no match is not an error
    r = sources.read_file("RAG", "src/a.py", 2, 1)
    assert r["text"] == "2: line2" and calls[-1][3:] == ["show", "origin/develop:src/a.py"]
    assert all(c[3] in ("grep", "show") for c in calls)                 # never a writing git command


def test_adf_text_and_jira_issue(monkeypatch):
    adf = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Wire the "},
           {"type": "mention", "attrs": {"text": "@Madhan"}}, {"type": "text", "text": " IR."}]},
           {"type": "bulletList", "content": [{"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "pin 11"}]}]}]}]}
    assert sources.adf_text(adf) == "Wire the @Madhan IR.\n- pin 11\n"
    monkeypatch.setattr(sources.jira, "read_env", lambda: {"JIRA_SITE": "https://x.atlassian.net", "JIRA_EMAIL": "a@b.c", "JIRA_TOKEN": "t"})
    body = {"fields": {"summary": "Wiring", "status": {"name": "To Do"}, "description": adf,
                       "comment": {"comments": [{"author": {"displayName": "Kavin"}, "created": "2026-12-04T20:00", "body": adf}]}}}
    got = sources.jira_issue("bha-459", opener=lambda req, timeout: io.BytesIO(json.dumps(body).encode()))
    assert got["key"] == "BHA-459" and got["status"] == "To Do" and got["comments"][0].startswith("Kavin 2026-12-04T20:00: Wire")
    with pytest.raises(ValueError):
        sources.jira_issue("not a key")
