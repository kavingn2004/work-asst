"""No network, no Chrome: a fake fetcher, a fake urlopen and a fake websocket module."""
import io
import json
import re
import sys
import types
import urllib.error
from pathlib import Path

import pytest

from app import loops, pull

SAMPLES = Path(__file__).resolve().parent.parent / "data" / "pull_sample"
NOW = "2026-12-04T10:00:00+05:30"


def sample(name):
    return json.loads((SAMPLES / f"{name}.json").read_text())


# ---- normalisers, against whatever is in data/pull_sample/

def test_normalise_loops_keeps_owner_rows_and_maps_fields():
    data = sample("open-loops")
    mine = [r for r in data["loops"] if r["owner"] == "kavin"]
    got = pull.normalise_loops(data)
    assert len(got) == len(mine) > 0
    for r, g in zip(mine, got):
        assert g == {"id": r["loop_id"] or "AT-" + r["id"], "kind": "loop", "source": "dashboard",
                     "title": r["title"], "status": r["status"], "raised": (r["raised_at"] or "")[:10] or None,
                     "link": r["airtable"]["url"], "about": r["note"] or "", "watch": None,
                     "slack": (r.get("source") or {}).get("url") if (r.get("source") or {}).get("kind") == "slack" else None,
                     "closed_on": r.get("closed_at")}


def test_normalise_watches_keeps_owner_rows_and_maps_fields():
    data = sample("decision-watches")
    mine = [w for w in data["watches"] if w["owner_user_id"] == "U0BNQGG020Y"
            or (not w["owner_user_id"] and re.search("kavin", w["owner_name"] or "", re.I))]
    got = pull.normalise_watches(data)
    assert len(got) == len(mine) > 0
    for w, g in zip(mine, got):
        assert g == {"id": w["watch_id"], "kind": "watch", "source": "dashboard", "title": w["decision"],
                     "status": w["status"], "raised": None, "link": None, "slack": w["thread_link"], "closed_on": w.get("closed_at"),
                     "about": w["next_step"] or "", "watch": w["watch_id"]}


def test_normalise_synthetic_specifics():
    ls = {x["id"]: x for x in pull.normalise_loops(sample("open-loops"))}
    ws = {x["id"]: x for x in pull.normalise_watches(sample("decision-watches"))}
    if "LOOP-1700000000001-SYN1" not in ls:
        pytest.skip("real samples in place")
    assert set(ls) == {"LOOP-1700000000001-SYN1", "AT-recSYN0000000002", "LOOP-1700000000004-SYN4"}
    assert ls["LOOP-1700000000001-SYN1"]["raised"] == "2026-12-01"
    assert ls["AT-recSYN0000000002"]["about"] == ""
    assert set(ws) == {"DW-1700000000011-SYW1", "DW-1700000000012-SYW2", "DW-1700000000014-SYW4"}


def test_closed_loop_and_answered_watch_close_on_merge():
    rows = pull.normalise_loops(sample("open-loops")) + pull.normalise_watches(sample("decision-watches"))
    d = loops.merge(loops.load(Path("/nonexistent")), rows, NOW)
    for r in rows:
        assert d["items"][r["id"]]["closed"] is (not loops.is_open(r["status"]))
    assert any(i["closed"] for i in d["items"].values()) and any(not i["closed"] for i in d["items"].values())


@pytest.mark.parametrize("fn,bad", [
    (pull.normalise_loops, []), (pull.normalise_loops, {"loops": {}}), (pull.normalise_loops, {"x": []}),
    (pull.normalise_watches, None), (pull.normalise_watches, {"watches": "no"}),
])
def test_wrong_shape_raises(fn, bad):
    with pytest.raises(pull.PullError, match="unexpected shape"):
        fn(bad)


def test_url_guard():
    pull.check_url(pull.DASH + "/api/open-loops")
    pull.check_url(pull.DASH + "/api/bays/decision-watches")
    for url in (pull.DASH + "/api/records/loops", pull.DASH + "/api/open-loops?x=1", "https://evil.example/api/open-loops"):
        with pytest.raises(pull.PullError, match="refused"):
            pull.check_url(url)


# ---- run: success and failure paths

def seeded(tmp_path):
    p = tmp_path / "loops.json"
    d = loops.load(p)
    loops.add_manual(d, "Keep me", "2026-12-08", False, "a", "h", "c", __import__("datetime").datetime(2026, 12, 4, 9))
    loops.save(d, p)
    return p, loops.load(p)["items"]


def ok_fetch():
    return {r: (200, "basic", (SAMPLES / f"{n}.json").read_text())
            for r, n in zip(pull.ROUTES, ("open-loops", "decision-watches"))}


def test_run_success(tmp_path):
    p, _ = seeded(tmp_path)
    assert pull.run(p, fetcher=ok_fetch, now=NOW) == 0
    d = loops.load(p)
    lp = d["meta"]["last_pull"]
    assert lp["ok"] is True and lp["at"] == NOW and lp["reason"] == ""
    assert lp["loops"] == len(pull.normalise_loops(sample("open-loops")))
    assert lp["watches"] == len(pull.normalise_watches(sample("decision-watches")))
    assert len(d["items"]) == 1 + lp["loops"] + lp["watches"]


@pytest.mark.parametrize("result,reason", [
    ({pull.ROUTES[0]: (401, "basic", "no"), pull.ROUTES[1]: (200, "basic", "{}")}, pull.NOT_LOGGED_IN),
    ({pull.ROUTES[0]: (403, "basic", ""), pull.ROUTES[1]: (200, "basic", "{}")}, pull.NOT_LOGGED_IN),
    ({pull.ROUTES[0]: (0, "opaqueredirect", ""), pull.ROUTES[1]: (0, "opaqueredirect", "")}, pull.NOT_LOGGED_IN),
    ({pull.ROUTES[0]: (302, "basic", ""), pull.ROUTES[1]: (200, "basic", "{}")}, pull.NOT_LOGGED_IN),
    ({pull.ROUTES[0]: (200, "basic", "<html>login</html>"), pull.ROUTES[1]: (200, "basic", "{}")}, "not JSON from /api/open-loops"),
    ({pull.ROUTES[0]: (200, "basic", '{"loops": {}}'), pull.ROUTES[1]: (200, "basic", '{"watches": []}')}, "unexpected shape: /api/open-loops"),
])
def test_run_bad_response_keeps_items(tmp_path, result, reason):
    p, before = seeded(tmp_path)
    assert pull.run(p, fetcher=lambda: result, now=NOW) == 1
    d = loops.load(p)
    assert d["items"] == before
    assert d["meta"]["last_pull"] == {"at": NOW, "ok": False, "reason": reason}


# ---- cdp_fetch_all with fakes

class FakeWS:
    def __init__(self, replies, sent):
        self.replies, self.sent, self.queue = replies, sent, []

    def send(self, msg):
        m = json.loads(msg)
        self.sent.append(m)
        url = re.search(r'fetch\("([^"]+)"', m["params"]["expression"]).group(1)
        r = self.replies(url)
        if isinstance(r, Exception):
            self.queue.append(r)
        elif isinstance(r, dict) and "exception" in r:  # the page threw, e.g. fetch rejected while navigating
            self.queue.append(json.dumps({"id": m["id"], "result": {"exceptionDetails": {
                "text": "Uncaught", "exception": {"description": r["exception"]}}}}))
        else:
            self.queue.append(json.dumps({"method": "Runtime.consoleAPICalled", "params": {}}))  # an event first
            self.queue.append(json.dumps({"id": m["id"], "result": {"result": {"type": "object", "value": r}}}))

    def recv(self):
        r = self.queue.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def close(self):
        pass


def fake_chrome(monkeypatch, tabs=None, replies=None, refuse=False):
    sent = []

    def urlopen(url, timeout=None):
        assert url == "http://127.0.0.1:9222/json"
        if refuse:
            raise urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))
        return io.BytesIO(json.dumps(tabs).encode())
    monkeypatch.setattr(pull.urllib.request, "urlopen", urlopen)

    mod = types.ModuleType("websocket")

    class WebSocketTimeoutException(Exception):
        pass
    mod.WebSocketTimeoutException = WebSocketTimeoutException
    mod.create_connection = lambda url, timeout=None: FakeWS(replies, sent)
    monkeypatch.setitem(sys.modules, "websocket", mod)
    return sent, mod


DASH_TAB = {"type": "page", "url": "https://dashboard.bhanetwork.org/bays", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/1"}


BLOCKERS = json.dumps({"rows": [{"loop_id": "LOOP-1700000000001-SYN1", "blocked_by": "Board A power", "unblock_date": "2026-12-20"}]})


def body_for(url):
    if url.endswith("/api/income-board/blockers"):
        return {"status": 200, "type": "basic", "text": BLOCKERS}
    name = "open-loops" if url.endswith("/api/open-loops") else "decision-watches"
    return {"status": 200, "type": "basic", "text": (SAMPLES / f"{name}.json").read_text()}


def test_cdp_fetch_all_reads_both_routes_get_only(monkeypatch):
    sent, _ = fake_chrome(monkeypatch, tabs=[{"type": "page", "url": "https://other.example"},
                                             {"type": "service_worker", "url": pull.DASH + "/sw.js"}, DASH_TAB],
                          replies=body_for)
    out = pull.cdp_fetch_all()
    assert set(out) == set(pull.ROUTES) and all(v[0] == 200 for v in out.values())
    assert [m["method"] for m in sent] == ["Runtime.evaluate"] * 3
    exprs = [m["params"]["expression"] for m in sent]
    assert [re.search(r'fetch\("([^"]+)"', e).group(1) for e in exprs] == [pull.DASH + r for r in pull.ROUTES]
    assert all("credentials:'include'" in e and "redirect:'manual'" in e and "method" not in e for e in exprs)
    assert all(m["params"]["awaitPromise"] and m["params"]["returnByValue"] for m in sent)


def run_with_fake(tmp_path):
    p, before = seeded(tmp_path)
    code = pull.run(p, now=NOW)        # default fetcher: cdp_fetch_all
    d = loops.load(p)
    assert code == 1 and d["items"] == before and d["meta"]["last_pull"]["ok"] is False
    return d["meta"]["last_pull"]["reason"]


def test_fail_no_chrome(monkeypatch, tmp_path):
    fake_chrome(monkeypatch, refuse=True)
    assert run_with_fake(tmp_path) == "Chrome not running with its debug port at http://127.0.0.1:9222"


def test_fail_no_dashboard_tab(monkeypatch, tmp_path):
    fake_chrome(monkeypatch, tabs=[{"type": "page", "url": "https://other.example", "webSocketDebuggerUrl": "ws://x"}])
    assert run_with_fake(tmp_path) == "no dashboard tab open"


def test_fail_401(monkeypatch, tmp_path):
    fake_chrome(monkeypatch, tabs=[DASH_TAB], replies=lambda u: {"status": 401, "type": "basic", "text": "unauthorised"})
    assert run_with_fake(tmp_path) == pull.NOT_LOGGED_IN


def test_fail_opaqueredirect(monkeypatch, tmp_path):
    fake_chrome(monkeypatch, tabs=[DASH_TAB], replies=lambda u: {"status": 0, "type": "opaqueredirect", "text": ""})
    assert run_with_fake(tmp_path) == pull.NOT_LOGGED_IN


def test_fail_bad_json(monkeypatch, tmp_path):
    fake_chrome(monkeypatch, tabs=[DASH_TAB], replies=lambda u: {"status": 200, "type": "basic", "text": "<!doctype html>"})
    assert run_with_fake(tmp_path) == "not JSON from /api/open-loops"


def test_fail_timeout(monkeypatch, tmp_path):
    fake_chrome(monkeypatch, tabs=[DASH_TAB],
                replies=lambda u: sys.modules["websocket"].WebSocketTimeoutException("timed out"))
    reason = run_with_fake(tmp_path)
    assert reason.startswith("timeout")


# ---- dry run from samples: prints, writes nothing

def test_dry_run_leaves_file_bytes_unchanged(tmp_path, capsys):
    p = tmp_path / "loops.json"
    d = loops.load(p)
    for it in loops.migrate_followups((Path(__file__).parent / "fixtures" / "followups.txt").read_text()):
        d["items"][it["id"]] = it
    loops.save(d, p)
    before = loops.load(p)
    assert pull.main(["--dry-run", "--from-samples", str(SAMPLES), "--loops", str(p)]) == 0
    assert loops.load(p) == before
    out = capsys.readouterr().out
    for word in ("added", "updated", "closed", "reopened"):
        assert re.search(rf"^{word}: \d+", out, re.M)
    assert "nothing saved" in out


def test_dry_run_report_categories():
    before = loops.load(Path("/nonexistent"))
    rows = [{"id": "LOOP-1700000000001-SYN1", "kind": "loop", "source": "dashboard", "title": "a", "status": "open",
             "raised": None, "link": None, "about": "", "watch": None}]
    mid = loops.merge(before, rows + [dict(rows[0], id="LOOP-1700000000002-SYN2", status="closed")], NOW)
    report = pull.diff(mid, loops.merge(mid, [dict(rows[0], title="b"), dict(rows[0], id="LOOP-1700000000002-SYN2")], NOW))
    assert report == {"added": [], "updated": ["LOOP-1700000000001-SYN1"], "closed": [],
                      "reopened": ["LOOP-1700000000002-SYN2"]}


def test_run_records_new_and_closed(tmp_path):
    from app import loops, pull
    path = tmp_path / "loops.json"
    d = {"meta": {"version": 1, "last_pull": None}, "items": {}}
    d["items"]["LOOP-1700000000009-OLD9"] = dict(loops._blank("LOOP-1700000000009-OLD9", "loop", "dashboard", "x"), title="old")
    loops.save(d, path)
    body = {"loops": [{"id": "rec1", "loop_id": "LOOP-1700000000001-NEW1", "title": "fresh", "owner": "kavin", "status": "open"}]}
    fake = lambda: {pull.ROUTES[0]: (200, "basic", json.dumps(body)), pull.ROUTES[1]: (200, "basic", json.dumps({"watches": []}))}
    assert pull.run(path, fetcher=fake, now="2026-12-05T09:00:00+05:30") == 0
    lp = loops.load(path)["meta"]["last_pull"]
    assert lp["new"] == [{"id": "LOOP-1700000000001-NEW1", "kind": "loop", "title": "fresh"}]
    assert lp["closed"] == ["LOOP-1700000000009-OLD9"]


def test_pull_waits_for_a_page_save_and_keeps_its_edit(tmp_path):
    import threading
    import time
    from app import loops, pull
    path = tmp_path / "loops.json"
    d = {"meta": {"version": 1, "last_pull": None}, "items": {}}
    d["items"]["LOOP-1700000000001-NEW1"] = dict(loops._blank("LOOP-1700000000001-NEW1", "loop", "dashboard", "x"), title="t")
    loops.save(d, path)
    body = {"loops": [{"id": "rec1", "loop_id": "LOOP-1700000000001-NEW1", "title": "fresh", "owner": "kavin", "status": "open"}]}
    fake = lambda: {pull.ROUTES[0]: (200, "basic", json.dumps(body)), pull.ROUTES[1]: (200, "basic", json.dumps({"watches": []}))}
    with loops.locked(path):  # the page, half-way through a save
        t = threading.Thread(target=pull.run, args=(path,), kwargs={"fetcher": fake})
        t.start()
        time.sleep(0.3)
        assert t.is_alive()  # the pull is waiting, not writing
        page = loops.load(path)
        page["items"]["LOOP-1700000000001-NEW1"]["close_msg"] = "my reply"
        loops.save(page, path)
    t.join(5)
    it = loops.load(path)["items"]["LOOP-1700000000001-NEW1"]
    assert it["close_msg"] == "my reply" and it["title"] == "fresh"  # both changes kept


def test_tab_error_is_retried_once_then_explained(monkeypatch):
    monkeypatch.setattr(pull.time, "sleep", lambda s: None)
    calls = {"n": 0}
    def flaky(url):  # first answer for open-loops throws (tab navigating), the retry works
        calls["n"] += 1
        return {"exception": "TypeError: Failed to fetch"} if calls["n"] == 1 else body_for(url)
    fake_chrome(monkeypatch, tabs=[DASH_TAB], replies=flaky)
    assert set(pull.cdp_fetch_all()) == set(pull.ROUTES) and calls["n"] == 4
    fake_chrome(monkeypatch, tabs=[DASH_TAB], replies=lambda u: {"exception": "TypeError: Failed to fetch"})
    with pytest.raises(pull.PullError) as e:
        pull.cdp_fetch_all()
    assert "TypeError: Failed to fetch" in str(e.value) and "Reload the dashboard tab" in str(e.value)


def test_blocked_by_is_pulled_and_its_failure_does_not_fail_the_pull(tmp_path):
    p, _ = seeded(tmp_path)
    res = {**ok_fetch(), pull.ROUTES[2]: (200, "basic", BLOCKERS)}
    assert pull.run(p, fetcher=lambda: res, now=NOW) == 0
    it = loops.load(p)["items"]["LOOP-1700000000001-SYN1"]
    assert it["blocked_by"] == "Board A power" and it["unblock_date"] == "2026-12-20"
    # blockers route down or garbled: loops still pull, the field is just empty
    for bad in ((500, "basic", "err"), (200, "basic", "<html>")):
        assert pull.run(p, fetcher=lambda: {**ok_fetch(), pull.ROUTES[2]: bad}, now=NOW) == 0
        assert loops.load(p)["items"]["LOOP-1700000000001-SYN1"]["blocked_by"] is None
    assert pull.run(p, fetcher=ok_fetch, now=NOW) == 0  # not fetched at all
