"""Jira reader: env, normaliser, failure paths. No network: urlopen is replaced."""
import io
import json
import urllib.error

import pytest

from app import jira

ENV = {"JIRA_SITE": "https://example.atlassian.net", "JIRA_EMAIL": "me@example.com", "JIRA_TOKEN": "t"}
ISSUE = {"key": "BHA-459", "fields": {"summary": "Wiring diagram", "status": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}},
         "priority": {"name": "Medium"}, "issuetype": {"name": "Task"}, "project": {"key": "BHA", "name": "VFARM"}, "duedate": "2026-12-06",
         "created": "2026-12-03T10:00:00.000+0530", "updated": "2026-12-04T20:00:00.000+0530", "resolutiondate": None}}


def fake(pages):
    calls = []
    def urlopen(req, timeout=None):
        calls.append(req)
        if isinstance(pages, Exception):
            raise pages
        return io.BytesIO(json.dumps(pages[len(calls) - 1]).encode())
    return urlopen, calls


def test_read_env(tmp_path, monkeypatch):
    for k in list(__import__("os").environ):
        if k.startswith("JIRA_"):
            monkeypatch.delenv(k)
    p = tmp_path / ".env"
    p.write_text('# mine\nJIRA_SITE=https://x.atlassian.net\nJIRA_EMAIL="a@b.c"\nOTHER=1\n')
    assert jira.read_env(p) == {"JIRA_SITE": "https://x.atlassian.net", "JIRA_EMAIL": "a@b.c", "OTHER": "1"}


def test_fetch_pages_and_normalises(monkeypatch):
    urlopen, calls = fake([{"issues": [ISSUE], "isLast": False, "nextPageToken": "p2"},
                           {"issues": [dict(ISSUE, key="BHA-460")], "isLast": True}])
    monkeypatch.setattr(jira.urllib.request, "urlopen", urlopen)
    got = jira.fetch(ENV)
    assert [g["key"] for g in got] == ["BHA-459", "BHA-460"] and len(calls) == 2
    assert got[0] == {"key": "BHA-459", "summary": "Wiring diagram", "status": "In Progress", "category": "indeterminate",
                      "priority": "Medium", "type": "Task", "project": "BHA", "project_name": "VFARM", "labels": [], "parent": None, "types": [], "assignee": None, "reporter": None,
                      "steps": {"repo": None, "done": None, "git": None}, "in_order": True, "due": "2026-12-06",
                      "created": "2026-12-03T10:00:00.000+0530", "updated": "2026-12-04T20:00:00.000+0530", "resolved": None,
                      "url": "https://example.atlassian.net/browse/BHA-459"}
    assert calls[0].get_method() == "GET" and "nextPageToken=p2" in calls[1].full_url


def test_run_fails_closed_and_keeps_old_tasks(tmp_path, monkeypatch):
    from app import db
    path = tmp_path / "w.db"
    db.put_all("jira", {"BHA-1": {"key": "BHA-1"}}, path)
    assert jira.run(path, env={}) == 1  # not set up
    d = jira.load(path)
    assert d["issues"] == [{"key": "BHA-1"}] and "not set up" in d["meta"]["last_pull"]["reason"]
    urlopen, _ = fake(urllib.error.HTTPError("u", 401, "no", {}, None))
    monkeypatch.setattr(jira.urllib.request, "urlopen", urlopen)
    assert jira.run(path, env=ENV) == 1
    assert "login refused" in jira.load(path)["meta"]["last_pull"]["reason"]
    assert jira.load(path)["issues"] == [{"key": "BHA-1"}]


def test_save_login_keeps_other_lines_and_is_private(tmp_path):
    import os, stat
    p = tmp_path / ".env"
    p.write_text("OTHER=1\nJIRA_TOKEN=old\n")
    jira.save_login("https://stacx24team.atlassian.net/", "me@example.com", "newtok", p)
    assert p.read_text() == "OTHER=1\nJIRA_SITE=https://stacx24team.atlassian.net\nJIRA_EMAIL=me@example.com\nJIRA_TOKEN=newtok\n"
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    assert jira.login_status(p) == {"site": "https://stacx24team.atlassian.net", "email": "me@example.com", "token_set": True}
    for bad in (("https://evil.com", "a@b.c", "t"), ("https://x.atlassian.net", "nope", "t"), ("https://x.atlassian.net", "a@b.c", "t\nJIRA_SITE=x")):
        with pytest.raises(ValueError):
            jira.save_login(*bad, p)


def test_run_keeps_team_tasks_apart(tmp_path, monkeypatch):
    p = tmp_path / "w.db"
    mine, theirs = {"key": "BHA-1", "updated": "2026-12-07"}, {"key": "BHA-2", "updated": "2026-12-07", "assignee": "Madhan Kumar"}
    monkeypatch.setattr(jira, "fetch", lambda env, jql=None: [theirs] if jql == jira.TEAM_JQL else [mine])
    assert jira.run(p, env=ENV) == 0
    d = jira.load(p)
    assert [i["key"] for i in d["issues"]] == ["BHA-1"] and [i["key"] for i in d["team"]] == ["BHA-2"]
    assert d["meta"]["last_pull"]["team"] == 1
