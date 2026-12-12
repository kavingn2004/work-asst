"""Server smoke tests on port 0 with tmp draft files and a tmp database built from the fixture. No real files touched."""
import importlib
import json
import re
import shutil
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from app import drafts, jira, loops, projects
from conftest import TEST_ENV

ROOT = Path(__file__).resolve().parent.parent
DRAFT = "==========\nMORNING\n==========\n\nhello\n\n==========\nEVENING\n==========\n\nbye\n"
LINK = "https://dashboard.bhanetwork.org/loops/x"


@pytest.fixture
def srv(tmp_path, monkeypatch):
    for tab in ("bha", "jira", "stacx"):  # drafts live in this test's database
        drafts.DbFile(tab).write_text(DRAFT)
    # built from the followups fixture, not data/loops.json: real pulls change that file
    d = {"meta": {"version": 1, "last_pull": None},
         "items": {i["id"]: i for i in loops.migrate_followups((ROOT / "tests" / "fixtures" / "followups.txt").read_text())}}
    d["items"]["LOOP-1700000000001-SYN1"] = dict(loops._blank("LOOP-1700000000001-SYN1", "loop", "dashboard", "x"),
                                                 title="Linked loop", link=LINK)
    d["items"]["LOOP-1700000000002-SYN2"] = dict(loops._blank("LOOP-1700000000002-SYN2", "loop", "dashboard", "x"),
                                                 title="Closed loop", closed=True)
    loops.save(d)  # into this test's own database (tests/conftest.py)
    monkeypatch.setenv("WA_WEB", str(tmp_path / "noweb"))  # old HTML pages at "/" unless a test builds one
    monkeypatch.setenv("WA_ENV", str(tmp_path / ".env"))   # no real Jira token
    importlib.reload(drafts)
    importlib.reload(loops)
    importlib.reload(jira)
    importlib.reload(projects)
    from app import server
    importlib.reload(server)
    httpd = server.make_server(0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", tmp_path
    httpd.shutdown()
    httpd.server_close()
    monkeypatch.delenv("WA_WEB")
    monkeypatch.setenv("WA_ENV", TEST_ENV)  # never unset: jira would fall back to the real .env
    importlib.reload(drafts)
    importlib.reload(loops)
    importlib.reload(jira)
    importlib.reload(projects)


def get(url):
    with urllib.request.urlopen(url) as r:
        return r.status, r.headers, r.read()


def post(url, **form):
    data = urllib.parse.urlencode(form).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data)) as r:
            return r.status, r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, None


def items(tmp):
    return loops.load()["items"]


@pytest.mark.parametrize("tab,title", [("bha", "BHA drafts"), ("jira", "Jira drafts"), ("stacx", "Stacx drafts"), ("loops", "Loops")])
def test_each_tab_renders(srv, tab, title):
    base, _ = srv
    status, _, body = get(f"{base}/?f={tab}")
    assert status == 200 and title in body.decode()


def test_default_tab_and_unknown_tab(srv):
    base, _ = srv
    assert "MORNING" in get(base + "/")[2].decode()
    with pytest.raises(urllib.error.HTTPError) as e:
        get(base + "/?f=nope")
    assert e.value.code == 400


def test_api_loops_json_is_file_bytes(srv):
    base, tmp = srv
    status, headers, body = get(base + "/api/loops.json")
    assert status == 200 and headers["Content-Type"].startswith("application/json")
    assert json.loads(body) == loops.load()


def test_loops_edit_changes_owner_fields_refuses_title(srv):
    base, tmp = srv
    id_ = "LOOP-1700000000001-SYN1"
    status, url = post(base + "/loops/edit", id=id_, due="2026-12-09", urgent="1", how_to_close="H",
                       close_msg="C", about="")
    assert status == 200 and url.endswith("/?f=loops")
    it = items(tmp)[id_]
    assert (it["due"], it["urgent"], it["how_to_close"], it["close_msg"]) == ("2026-12-09", True, "H", "C")
    assert it["about_edited"] is False                         # about not changed, so not marked edited
    assert post(base + "/loops/edit", id=id_, due="2026-12-10", title="Hacked")[0] == 400
    it = items(tmp)[id_]
    assert it["title"] == "Linked loop" and it["due"] == "2026-12-09"
    assert post(base + "/loops/edit", id="NOPE", due="")[0] == 400
    assert post(base + "/loops/edit", id=id_, due="soon")[0] == 400
    post(base + "/loops/edit", id=id_, due="", about="mine")
    it = items(tmp)[id_]
    assert it["due"] is None and it["urgent"] is False and it["about"] == "mine" and it["about_edited"] is True


def test_loops_done_sets_closed(srv):
    base, tmp = srv
    assert post(base + "/loops/done", id="LOOP-1700000000001-SYN1")[0] == 200
    it = items(tmp)["LOOP-1700000000001-SYN1"]
    assert it["closed"] is True and it["closed_by"] == "owner"
    assert post(base + "/loops/done", id="NOPE")[0] == 400


def test_loops_add_creates_manual(srv):
    base, tmp = srv
    n = len(items(tmp))
    assert post(base + "/loops/add", title="New thing", due="2026-12-10", about="A", how_to_close="H", close_msg="")[0] == 200
    new = [i for i in items(tmp).values() if i["title"] == "New thing"]
    assert len(items(tmp)) == n + 1 and new[0]["source"] == "manual" and new[0]["due"] == "2026-12-10"
    assert post(base + "/loops/add", title="", due="")[0] == 400


def test_drafts_edit_clear_undo_over_http(srv):
    base, tmp = srv
    f = drafts.DbFile("bha")
    assert post(base + "/edit", f="bha", i="0", body="changed")[0] == 200
    assert "changed" in f.read_text() and "bye" in f.read_text()
    post(base + "/clear", f="bha", i="1")
    assert "EVENING" not in f.read_text() and "changed" in f.read_text()
    post(base + "/undo", f="bha")
    assert "EVENING" in f.read_text()
    assert post(base + "/clear", f="bha", i="9")[0] == 400
    assert post(base + "/clear", f="loops", i="0")[0] == 400
    assert drafts.DbFile("jira").read_text() == DRAFT


@pytest.mark.parametrize("tab", ["loops", "bha"])
def test_no_external_src_or_href(srv, tab):
    base, _ = srv
    body = get(f"{base}/?f={tab}&s=all")[2].decode()
    ext = re.findall(r'(?:src|href)="(https?:[^"]*)"', body)
    assert set(ext) <= {LINK}
    if tab == "loops":
        assert ext == [LINK]
    assert "<link" not in body and "@import" not in body


def test_viewport_and_sticky_bar(srv):
    base, _ = srv
    body = get(base + "/?f=loops")[2].decode()
    assert '<meta name="viewport"' in body and "position:sticky" in body.replace(" ", "")
    assert "[hidden]{display:none!important}" in body   # display:flex/grid classes must not unhide forms


def test_loops_chips_filter_and_last_pull(srv):
    base, tmp = srv
    body = get(base + "/?f=loops")[2].decode()
    open_n = sum(1 for i in items(tmp).values() if not i["closed"])
    assert f'All <b>{open_n}</b>' in body and 'Closed <b>1</b>' in body
    assert "Not pulled yet" in body and "Closed loop" not in body and "data-search=" in body
    closed = get(base + "/?f=loops&s=closed")[2].decode()
    assert "Closed loop" in closed and "Linked loop" not in closed


def test_api_state_and_react_post(srv):
    base, tmp = srv
    st = json.loads(get(base + "/api/state")[2])
    assert [s["title"] for s in st["drafts"]["bha"]["sections"]] == ["MORNING", "EVENING"]
    loop = next(l for l in st["loops"] if l["id"] == "LOOP-1700000000001-SYN1")
    assert loop["short_id"] == "SYN1" and loop["state"] == "later"
    req = urllib.request.Request(base + "/loops/done", data=b"id=LOOP-1700000000001-SYN1", headers={"X-WA": "1"})
    with urllib.request.urlopen(req) as r:
        assert r.status == 204
    assert items(tmp)["LOOP-1700000000001-SYN1"]["closed"] is True


def test_react_index_and_assets(srv, monkeypatch):
    base, tmp = srv
    from app import server
    (tmp / "noweb" / "assets").mkdir(parents=True)
    (tmp / "noweb" / "index.html").write_text("<div id=root></div>")
    (tmp / "noweb" / "assets" / "a.js").write_text("x")
    assert get(base + "/")[2] == b"<div id=root></div>"
    assert "MORNING" in get(base + "/?f=bha")[2].decode()
    assert get(base + "/assets/a.js")[2] == b"x"
    for page in ("/bha", "/loops", "/vfarm-edge", "/tasks"):
        assert get(base + page)[2] == b"<div id=root></div>"
    assert get(base + "/loops?s=all")[2] == b"<div id=root></div>"
    with pytest.raises(urllib.error.HTTPError):
        get(base + "/assets/../index.html")


def test_pull_button_keeps_a_copy(srv, monkeypatch):
    base, tmp = srv
    import sys
    from app import server
    monkeypatch.setattr(server, "PULL_CMD", [sys.executable, "-c", "print('ok')"])
    req = urllib.request.Request(base + "/pull", data=b"", headers={"X-WA": "1"})
    with urllib.request.urlopen(req) as r:
        assert r.status == 204
    assert json.loads((tmp / "loops.before-pull.json").read_text()) == loops.load()
    monkeypatch.setattr(server, "PULL_CMD", [sys.executable, "-c", "import sys; print('not logged in'); sys.exit(1)"])
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(urllib.request.Request(base + "/pull", data=b"", headers={"X-WA": "1"}))
    assert e.value.code == 502 and b"not logged in" in e.value.read()


def test_open_in_chrome_refuses_other_sites_and_reports_no_chrome(srv, monkeypatch):
    base, _ = srv
    from app import server
    monkeypatch.setattr(server, "CDP", "http://127.0.0.1:9")  # nothing listens there
    def post_open(url):
        req = urllib.request.Request(base + "/open", data=urllib.parse.urlencode({"url": url}).encode(), headers={"X-WA": "1"})
        try:
            return urllib.request.urlopen(req).status
        except urllib.error.HTTPError as e:
            return e.code
    assert post_open("https://evil.example.com/x") == 400
    assert post_open("http://bayshorizonnetwork.slack.com/x") == 400
    assert post_open("https://bayshorizonnetwork.slack.com/archives/C1/p1") == 503


def test_slack_web_url():
    from app import server
    assert server.slack_web_url("https://bayshorizonnetwork.slack.com/archives/C0BN30RU3UK/p1796137547057289") == \
        "https://bayshorizonnetwork.slack.com/messages/C0BN30RU3UK/convo/C0BN30RU3UK-1796137547.057289"
    assert server.slack_web_url("https://dashboard.bhanetwork.org/open-loops/x") == "https://dashboard.bhanetwork.org/open-loops/x"


def test_state_carries_jira_tasks(srv):
    base, tmp = srv
    from app import db
    db.put_all("jira", {"BHA-1": {"key": "BHA-1"}})
    db.put_meta("jira_last_pull", {"at": "x", "ok": True})
    st = json.loads(get(base + "/api/state")[2])
    assert st["jira"]["issues"] == [{"key": "BHA-1"}] and st["jira"]["last_pull"]["ok"] is True


def test_jira_login_needs_page_header_and_never_returns_token(srv, monkeypatch):
    base, tmp = srv
    import sys
    from app import server
    monkeypatch.setattr(server, "PULL_CMD", [sys.executable, "-c", "pass"])
    data = urllib.parse.urlencode({"site": "https://stacx24team.atlassian.net", "email": "me@example.com", "token": "sekret"}).encode()
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(urllib.request.Request(base + "/jira/login", data=data))  # no X-WA: another site's form
    assert e.value.code == 403 and not (tmp / ".env").exists()
    with urllib.request.urlopen(urllib.request.Request(base + "/jira/login", data=data, headers={"X-WA": "1"})) as r:
        assert r.status == 204
    assert "JIRA_TOKEN=sekret" in (tmp / ".env").read_text()
    st = get(base + "/api/state")[2].decode()
    assert "sekret" not in st and json.loads(st)["jira"]["login"]["token_set"] is True


def test_project_summary_edit(srv):
    base, tmp = srv
    def post_edit(**form):
        req = urllib.request.Request(base + "/projects/edit", data=urllib.parse.urlencode(form).encode(), headers={"X-WA": "1"})
        try:
            return urllib.request.urlopen(req).status
        except urllib.error.HTTPError as e:
            return e.code
    assert post_edit(project="VFARM", about="Vertical farm", blockers="none") == 204
    st = json.loads(get(base + "/api/state")[2])
    assert st["projects"]["VFARM"]["about"] == "Vertical farm" and st["projects"]["VFARM"]["updated_by"] == "owner"
    assert st["projects"]["RAG"]["about"] == ""
    assert post_edit(project="NOPE", about="x") == 400
    assert post_edit(project="VFARM", secret="x") == 400


def test_loop_proof_upload_and_view(srv):
    base, tmp = srv
    body = (b'--B\r\nContent-Disposition: form-data; name="id"\r\n\r\nLOOP-1700000000001-SYN1\r\n'
            b'--B\r\nContent-Disposition: form-data; name="file"; filename="proof.txt"\r\nContent-Type: text/plain\r\n\r\nok\r\n--B--\r\n')
    req = urllib.request.Request(base + "/loops/proof", data=body, headers={"Content-Type": "multipart/form-data; boundary=B"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)                                   # no X-WA: refused
    assert e.value.code == 403
    req.add_header("X-WA", "1")
    with urllib.request.urlopen(req) as r:
        (saved,) = json.loads(r.read())
    assert items(tmp)["LOOP-1700000000001-SYN1"]["proof"][0]["name"] == "proof.txt"
    assert get(base + "/files/" + saved["file"])[2] == b"ok"
    with pytest.raises(urllib.error.HTTPError):
        get(base + "/files/../../.env")


def test_page_gets_plain_text_errors(srv):
    base, _ = srv
    req = urllib.request.Request(base + "/bot/action", data=b"id=nope&decision=apply", headers={"X-WA": "1"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 400 and e.value.read() == b"no such change"


def test_cleanup_today_marks_long_idle_tasks(srv):
    from datetime import date
    from app import db, server
    today = date.today().isoformat()
    db.put_all("jira", {"BHA-1": {"key": "BHA-1", "updated": "2026-08-20T10:00", "resolved": None},
                        "BHA-2": {"key": "BHA-2", "updated": today + "T08:00", "resolved": None}}, now="2026-01-01T00:00:00+05:30")
    db.put_all("jira", {"BHA-1": {"key": "BHA-1", "updated": today + "T16:14", "resolved": today + "T16:14"},
                        "BHA-2": {"key": "BHA-2", "updated": today + "T16:20", "resolved": today + "T16:20"}})
    assert server.cleanup_today(date.today()) == ["BHA-1"]     # idle since August: clean-up; BHA-2 was worked on
    db.put_all("jira", {**db.get_all("jira"), "BHA-3": {"key": "BHA-3", "updated": "2026-11-16T10:00", "resolved": None}}, now="2026-01-01T00:00:00+05:30")
    db.put_all("jira", {**db.get_all("jira"), "BHA-3": {"key": "BHA-3", "updated": today + "T11:06", "resolved": today + "T11:06"}})
    assert "BHA-3" not in server.cleanup_today(date.today())   # idle 3 weeks but closed on its own: today's work
