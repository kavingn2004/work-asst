"""Live sources for WA Bot: input checks, git/gh commands and Jira text. Everything external is faked."""
import io
import json
import urllib.error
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
                       "comment": {"comments": [{"author": {"displayName": "Kavin"}, "created": "2026-12-04T20:00", "body": adf}]},
                       "attachment": [{"filename": "form.png", "mimeType": "image/png", "size": 204800, "author": {"displayName": "Kavin"},
                                       "created": "2026-12-04T19:00:00.000+0530", "content": "https://x.atlassian.net/att/1"}]}}
    got = sources.jira_issue("bha-459", opener=lambda req, timeout: io.BytesIO(json.dumps(body).encode()))
    assert got["key"] == "BHA-459" and got["status"] == "To Do" and got["comments"][0].startswith("Kavin 2026-12-04T20:00: Wire")
    assert got["attachments"] == [{"file": "form.png", "type": "image/png", "kb": 200, "by": "Kavin",
                                   "added": "2026-12-04T19:00", "link": "https://x.atlassian.net/att/1"}]
    with pytest.raises(ValueError):
        sources.jira_issue("not a key")


def test_jira_move_picks_transition_and_posts(monkeypatch):
    monkeypatch.setattr(sources.jira, "read_env", lambda: {"JIRA_SITE": "https://x.atlassian.net", "JIRA_EMAIL": "a@b.c", "JIRA_TOKEN": "t"})
    sent = []
    def opener(req, timeout):
        sent.append((req.get_method(), req.full_url, req.data))
        body = {"transitions": [{"id": "21", "name": "Start", "to": {"name": "In Progress"}},
                                {"id": "31", "name": "Finish", "to": {"name": "Done"}}]} if req.get_method() == "GET" else {}
        return io.BytesIO(json.dumps(body).encode() if body else b"")
    assert sources.jira_move("BHA-460", "in progress", opener)["id"] == "21"
    assert sent[-1] == ("POST", "https://x.atlassian.net/rest/api/3/issue/BHA-460/transitions", b'{"transition": {"id": "21"}}')
    with pytest.raises(ValueError):
        sources.jira_move("BHA-460", "Review", opener)           # not a possible move: nothing posted
    assert [m for m, *_ in sent].count("POST") == 1


def test_jira_create_builds_fields(monkeypatch):
    monkeypatch.setattr(sources.jira, "read_env", lambda: {"JIRA_SITE": "https://x.atlassian.net", "JIRA_EMAIL": "a@b.c", "JIRA_TOKEN": "t"})
    sent = []
    parent_level = {"BHA-441": 0, "BHA-400": 1}  # a Task, an Epic
    def opener(req, timeout):
        sent.append((req.get_method(), req.full_url, json.loads(req.data) if req.data else None))
        if "createmeta" in req.full_url:
            return io.BytesIO(json.dumps({"issueTypes": [{"name": "Task"}, {"name": "Subtask", "subtask": True}]}).encode())
        if "fields=issuetype" in req.full_url:
            k = req.full_url.split("/issue/")[1].split("?")[0]
            return io.BytesIO(json.dumps({"fields": {"issuetype": {"hierarchyLevel": parent_level[k]}}}).encode())
        return io.BytesIO(b'{"key": "BHA-470"}')
    key = sources.jira_create("BHA", "Send PCB PDFs", "line 1\n\nline 3", "2026-12-07", "acc-1", ["pcb"], "BHA-441", opener=opener)
    assert key == "BHA-470"
    method, url, body = sent[-1]
    f = body["fields"]
    assert (method, url) == ("POST", "https://x.atlassian.net/rest/api/3/issue")
    assert f["project"] == {"key": "BHA"} and f["duedate"] == "2026-12-07" and f["assignee"] == {"accountId": "acc-1"}
    assert f["parent"] == {"key": "BHA-441"} and f["labels"] == ["pcb"] and len(f["description"]["content"]) == 3
    assert f["issuetype"] == {"name": "Subtask"}               # child of a Task = the project's sub-task type
    sources.jira_create("BHA", "Under an epic", parent="BHA-400", opener=opener)
    assert sent[-1][2]["fields"]["issuetype"] == {"name": "Task"}  # child of an Epic stays a Task
    sources.jira_create("BHA", "No parent", opener=opener)
    assert sent[-1][2]["fields"]["issuetype"] == {"name": "Task"} and "parent" not in sent[-1][2]["fields"]
    with pytest.raises(ValueError):
        sources.jira_create("BHA", "  ", opener=opener)


def test_jira_error_says_why(monkeypatch):
    monkeypatch.setattr(sources.jira, "read_env", lambda: {"JIRA_SITE": "https://x.atlassian.net", "JIRA_EMAIL": "a@b.c", "JIRA_TOKEN": "t"})
    def opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {},
                                     io.BytesIO(b'{"errorMessages": [], "errors": {"issuetype": "Specify a valid issue type"}}'))
    with pytest.raises(ValueError, match="Jira refused \\(400\\): issuetype: Specify a valid issue type"):
        sources.jira_create("BHA", "x", opener=opener)


def test_jira_edit_puts_summary_and_labels(monkeypatch):
    monkeypatch.setattr(sources.jira, "read_env", lambda: {"JIRA_SITE": "https://x.atlassian.net", "JIRA_EMAIL": "a@b.c", "JIRA_TOKEN": "t"})
    sent = []
    def opener(req, timeout):
        sent.append((req.get_method(), req.full_url, json.loads(req.data)))
        return io.BytesIO(b"")
    sources.jira_edit("BHA-463", "[VFARM EDGE] - Send PDFs", ["vfarm-edge"], opener=opener)
    assert sent[-1] == ("PUT", "https://x.atlassian.net/rest/api/3/issue/BHA-463",
                        {"fields": {"summary": "[VFARM EDGE] - Send PDFs"}, "update": {"labels": [{"add": "vfarm-edge"}]}})
