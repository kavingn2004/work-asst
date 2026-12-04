"""Server smoke tests on port 0 with tmp draft files and a tmp copy of data/loops.json. No real files touched."""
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

from app import drafts, loops

ROOT = Path(__file__).resolve().parent.parent
DRAFT = "==========\nMORNING\n==========\n\nhello\n\n==========\nEVENING\n==========\n\nbye\n"
LINK = "https://dashboard.bhanetwork.org/loops/x"


@pytest.fixture
def srv(tmp_path, monkeypatch):
    for env, name in (("WA_BHA_DRAFT", "bha.txt"), ("WA_JIRA_DRAFT", "jira.txt"), ("WA_STACX_DRAFT", "stacx.txt")):
        (tmp_path / name).write_text(DRAFT)
        monkeypatch.setenv(env, str(tmp_path / name))
    shutil.copy(ROOT / "data" / "loops.json", tmp_path / "loops.json")
    d = loops.load(tmp_path / "loops.json")
    d["items"]["LOOP-1700000000001-SYN1"] = dict(loops._blank("LOOP-1700000000001-SYN1", "loop", "dashboard", "x"),
                                                 title="Linked loop", link=LINK)
    d["items"]["LOOP-1700000000002-SYN2"] = dict(loops._blank("LOOP-1700000000002-SYN2", "loop", "dashboard", "x"),
                                                 title="Closed loop", closed=True)
    loops.save(d, tmp_path / "loops.json")
    monkeypatch.setenv("WA_LOOPS", str(tmp_path / "loops.json"))
    monkeypatch.setenv("WA_TIMES", str(tmp_path / "times.json"))
    importlib.reload(drafts)
    importlib.reload(loops)
    from app import server
    importlib.reload(server)
    httpd = server.make_server(0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", tmp_path
    httpd.shutdown()
    httpd.server_close()
    for env in ("WA_BHA_DRAFT", "WA_JIRA_DRAFT", "WA_STACX_DRAFT", "WA_LOOPS", "WA_TIMES"):
        monkeypatch.delenv(env)
    importlib.reload(drafts)
    importlib.reload(loops)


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
    return json.loads((tmp / "loops.json").read_text())["items"]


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
    assert body == (tmp / "loops.json").read_bytes()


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
    f = tmp / "bha.txt"
    assert post(base + "/edit", f="bha", i="0", body="changed")[0] == 200
    assert "changed" in f.read_text() and "bye" in f.read_text()
    post(base + "/clear", f="bha", i="1")
    assert "EVENING" not in f.read_text() and "changed" in f.read_text()
    post(base + "/undo", f="bha")
    assert "EVENING" in f.read_text()
    assert post(base + "/clear", f="bha", i="9")[0] == 400
    assert post(base + "/clear", f="loops", i="0")[0] == 400
    assert (tmp / "jira.txt").read_text() == DRAFT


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
