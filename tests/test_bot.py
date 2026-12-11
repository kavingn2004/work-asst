"""Bot: tool server, runner and Apply, with a fake Claude CLI. No real Claude, no network."""
import io
import json

import pytest

from app import bot, botmcp, db, drafts, loops


class FakeClaude:
    """Stands in for `claude -p`: reads the chat id from the MCP config like the real tool server, proposes a draft,
    prints stream-json."""
    calls, cwds = [], []

    def __init__(self, cmd, **kw):
        FakeClaude.calls.append(cmd)
        FakeClaude.cwds.append(kw.get("cwd", ""))
        cfg = json.load(open(cmd[cmd.index("--mcp-config") + 1]))
        botmcp.SID = cfg["mcpServers"]["wa"]["env"]["WA_BOT_SID"]
        botmcp.t_propose_add_draft("bha", "Test draft", "hello", "asked")
        events = [{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__wa__propose_add_draft",
                                                                  "input": {"tab": "bha"}}]}},
                  {"type": "result", "result": "Proposed a draft, press Apply.", "is_error": False}]
        self.stdin = io.StringIO()
        self.stdout = io.StringIO("".join(json.dumps(e) + "\n" for e in events))
        self.stderr = io.StringIO()
        self.returncode = 0

    def wait(self):
        return 0

    def kill(self):
        pass


def test_tools_list_and_read():
    names = [t["name"] for t in botmcp.tool_list()]
    assert "search" in names and "propose_add_draft" in names and not any(n.startswith(("bash", "write", "edit")) for n in names)
    r = botmcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_loops", "arguments": {"filter": "nope"}}})
    assert r["result"]["isError"] is True  # bad input goes back to the model as an error, the server keeps running


def test_send_runs_cli_with_only_our_tools_and_apply():
    cid = bot.send(None, "make a draft", popen=FakeClaude, wait=True)
    cmd = FakeClaude.calls[-1]
    assert cmd[cmd.index("--tools") + 1] == "Read" and "--strict-mcp-config" in cmd and "--session-id" in cmd
    assert FakeClaude.cwds[-1].endswith("uploads/bot")          # Read works only inside the uploads folder
    m = bot.get_chat(cid)["messages"][-1]
    assert m["role"] == "bot" and "Apply" in m["text"] and m["steps"] == ["propose_add_draft(tab=bha)"]
    (aid,) = m["actions"]
    assert drafts.DbFile("bha").read_text() == ""            # proposed only: nothing written yet
    bot.apply_action(aid, "apply")
    assert "Test draft" in drafts.DbFile("bha").read_text()  # applied
    with pytest.raises(ValueError):
        bot.apply_action(aid, "apply")                         # used once
    bot.send(cid, "again", popen=FakeClaude, wait=True)
    assert "--resume" in FakeClaude.calls[-1]                  # same Claude session continues


def test_discard_and_set_close_msg(monkeypatch):
    loops.save({"meta": {"version": 1}, "items": {"LOOP-1700000000001-ABCD": dict(loops._blank("LOOP-1700000000001-ABCD", "loop", "dashboard", "x"))}})
    botmcp.SID = "s1"
    a1 = botmcp.t_propose_set_close_msg("ABCD", "closing it")["proposed"]
    a2 = botmcp.t_propose_mark_done("ABCD")["proposed"]
    bot.apply_action(a1, "apply")
    bot.apply_action(a2, "discard")
    it = loops.load()["items"]["LOOP-1700000000001-ABCD"]
    assert it["close_msg"] == "closing it" and it["closed"] is False


def test_edit_loop_how_to_close():
    loops.save({"meta": {"version": 1}, "items": {"LOOP-1700000000001-FWSU": dict(loops._blank("LOOP-1700000000001-FWSU", "loop", "dashboard", "x"))}})
    botmcp.SID = "s2"
    aid = botmcp.t_propose_edit_loop("FWSU", {"how_to_close": "1. flash\n2. test", "due": "2026-12-07"})["proposed"]
    assert loops.load()["items"]["LOOP-1700000000001-FWSU"]["how_to_close"] == ""   # proposed only
    bot.apply_action(aid, "apply")
    it = loops.load()["items"]["LOOP-1700000000001-FWSU"]
    assert it["how_to_close"] == "1. flash\n2. test" and it["due"] == "2026-12-07"
    with pytest.raises(ValueError):
        botmcp.t_propose_edit_loop("FWSU", {"title": "x"})                          # not an owner field


def test_uploads_names_paths_and_multipart():
    from app import uploads
    info = uploads.save("bot", "../../etc/pass wd.png", b"x")
    assert info["name"] == "pass wd.png" and info["file"].startswith("bot/") and uploads.path_of(info["file"]).read_bytes() == b"x"
    with pytest.raises(ValueError):
        uploads.path_of("../../.env")
    body = (b'--B\r\nContent-Disposition: form-data; name="key"\r\n\r\nBHA-1\r\n'
            b'--B\r\nContent-Disposition: form-data; name="file"; filename="a.png"\r\nContent-Type: image/png\r\n\r\nPNG\r\n--B--\r\n')
    assert uploads.parse_multipart("multipart/form-data; boundary=B", body) == ({"key": "BHA-1"}, [("a.png", b"PNG", "image/png")])


def test_send_with_file_puts_path_in_prompt():
    from app import uploads
    f = uploads.save("bot", "shot.png", b"PNG")
    seen = {}
    class Echo(FakeClaude):
        def __init__(self, cmd, **kw):
            super().__init__(cmd, **kw)
            self.stdin = type("W", (), {"write": lambda _s, t: seen.setdefault("prompt", t), "close": lambda _s: None})()
    cid = bot.send(None, "what is this?", popen=Echo, wait=True, files=[f])
    assert str(uploads.path_of(f["file"])) in seen["prompt"] and bot.get_chat(cid)["messages"][0]["files"][0]["name"] == "shot.png"


def test_apply_replaces_older_versions_only():
    loops.save({"meta": {"version": 1}, "items": {"LOOP-1700000000001-ABCD": dict(loops._blank("LOOP-1700000000001-ABCD", "loop", "dashboard", "x"))}})
    botmcp.SID = "s3"
    v1 = botmcp.t_propose_set_close_msg("ABCD", "first try")["proposed"]
    v2 = botmcp.t_propose_set_close_msg("ABCD", "second try")["proposed"]
    d1 = botmcp.t_propose_add_draft("bha", "Reply to Jason", "Hi Jason, v1")["proposed"]
    d2 = botmcp.t_propose_add_draft("bha", "Reply to Jason", "Hi Jason, v2")["proposed"]
    other = botmcp.t_propose_add_draft("bha", "Note to Madhan", "Hi Madhan")["proposed"]
    bot.apply_action(v2, "apply")
    bot.apply_action(d2, "apply")
    st = {k: v["status"] for k, v in db.get_all("action").items()}
    assert st[v1] == "superseded" and st[d1] == "superseded" and st[other] == "pending"


def test_bot_reminder_proposal_applies():
    from app import reminders
    botmcp.SID = "s4"
    aid = botmcp.t_propose_add_reminder("Call Sanshiba about the quote", "2026-12-07 10:00", "none")["proposed"]
    assert reminders.all_() == []                                   # proposed only
    bot.apply_action(aid, "apply")
    assert [(r["text"], r["at"]) for r in reminders.all_()] == [("Call Sanshiba about the quote", "2026-12-07T10:00")]
    with pytest.raises(ValueError):
        botmcp.t_propose_add_reminder("x", "tomorrow")


def test_project_tag_is_required_and_normalised():
    assert botmcp.tagged("VFARM EDGE", "Send PCB PDFs", ["pcb"]) == ("VFARM EDGE", "[VFARM EDGE] - Send PCB PDFs", ["vfarm-edge", "pcb"])
    assert botmcp.tagged("vfarm-edge", "[VFARM] - Send PCB PDFs", ["vfarm"])[1:] == ("[VFARM EDGE] - Send PCB PDFs", ["vfarm-edge"])
    assert botmcp.tagged("BHARAG", "Fix ledger", None)[1] == "[RAG] - Fix ledger"
    with pytest.raises(ValueError):
        botmcp.tagged("", "Send PCB PDFs", None)                    # no project: refused, never guessed
    with pytest.raises(ValueError):
        botmcp.t_propose_create_jira("Send PCB PDFs", "", "Implementation")


def test_task_type_required_and_comment_kinds():
    assert botmcp.typed("implementation", ["vfarm-edge", "plan"]) == ["vfarm-edge", "implementation"]   # one type only
    assert botmcp.typed("Physcial", []) == ["physical"]
    with pytest.raises(ValueError):
        botmcp.typed("", [])
    botmcp.SID = "s5"
    with pytest.raises(ValueError):
        botmcp.t_propose_jira_comment("BHA-463", "repo", "started the work")       # not recognisable as Repo & branch
    aid = botmcp.t_propose_jira_comment("BHA-463", "repo", "Repo & Brach: vfarm-edge / feature_pcb_build")["proposed"]
    assert db.get_doc("action", aid)[0]["args"]["kind"] == "repo"


def test_odd_event_does_not_leave_chat_running(monkeypatch):
    """A stream-json line whose "message" is a string once crashed the run thread and left the chat stuck "running"."""
    class Odd(FakeClaude):
        def __init__(self, cmd, **kw):
            super().__init__(cmd, **kw)
            self.stdout = io.StringIO(json.dumps({"type": "system", "message": "note"}) + "\n" +
                                      json.dumps({"type": "result", "result": "ok", "is_error": False}) + "\n")
    assert bot._step({"type": "system", "message": "note"}) == []
    cid = bot.send(None, "hi", popen=Odd, wait=True)
    assert bot.get_chat(cid)["running"] is False and bot.get_chat(cid)["messages"][-1]["text"] == "ok"
    monkeypatch.setattr(bot, "_step", lambda ev: 1 / 0)            # any crash ends the run with an error
    bot.send(cid, "again", popen=Odd, wait=True)
    c = bot.get_chat(cid)
    assert c["running"] is False and c["messages"][-1]["error"] and "ZeroDivisionError" in c["messages"][-1]["text"]


def test_apply_refreshes_jira_after_the_write_lock(monkeypatch):
    """The task refresh writes the database itself: run inside Apply's transaction it waited on it, and several
    Applies in a row ended in "database is locked" (shown as "cannot rollback - no transaction is active")."""
    from app import sources
    monkeypatch.setattr(sources, "jira_create", lambda *a, **k: "BHA-999")
    ran = []
    monkeypatch.setattr(bot.subprocess, "run", lambda *a, **k: ran.append(db._active.get()))
    db.put_doc("action", "a1", {"id": "a1", "sid": "s1", "type": "create_jira", "status": "pending", "at": bot.now(),
                                "args": {"project": "BHA", "summary": "[VFARM] - x", "description": "", "due": None,
                                         "assignee_id": None, "parent": "BHA-469"}})
    assert bot.apply_action("a1", "apply")["result"] == {"key": "BHA-999"}
    assert ran == [None]                                          # refresh ran once, with no transaction open


def test_tx_keeps_the_real_error_when_begin_fails(tmp_path):
    import sqlite3
    path = tmp_path / "t.db"
    hold = db.connect(path)
    hold.execute("BEGIN IMMEDIATE")                               # another writer holds the lock
    con = db.connect(path)
    con.execute("PRAGMA busy_timeout=50")
    with pytest.MonkeyPatch.context() as m:
        m.setattr(db, "connect", lambda p=None: con)
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            with db.tx(path):
                pass
    hold.execute("ROLLBACK")


def test_stop_ends_the_answer():
    """Esc on the page posts /bot/stop: Claude is killed and the chat gets "Stopped." instead of hanging."""
    import threading
    gate = threading.Event()

    class Slow(FakeClaude):
        def __init__(self, cmd, **kw):
            super().__init__(cmd, **kw)
            def lines():                                                 # no output until killed, like a CLI still thinking
                gate.wait(5)
                return
                yield
            self.stdout = lines()
            self.returncode = 0
        def kill(self):
            self.returncode = -9
            gate.set()
        def wait(self):
            return self.returncode
    cid = bot.send(None, "long question", popen=Slow)
    import time
    for _ in range(50):
        if bot.RUNS.get(cid, {}).get("proc"):
            break
        time.sleep(0.02)
    bot.stop(cid)
    for _ in range(100):
        if not bot.get_chat(cid)["running"]:
            break
        time.sleep(0.02)
    m = bot.get_chat(cid)["messages"][-1]
    assert m["text"] == "Stopped." and m.get("stopped") and not m["error"]
    with pytest.raises(ValueError):
        bot.stop(cid)                                                    # nothing running any more


def test_rename_chat():
    from app import db
    db.put_doc("chat", "c1", {"id": "c1", "title": "old", "created": "x", "updated": "x", "messages": []})
    bot.rename_chat("c1", "  pH 4 plan  ")
    assert db.get_doc("chat", "c1")[0]["title"] == "pH 4 plan"
    for bad in (("c1", ""), ("c1", "x" * 121), ("nope", "x")):
        with pytest.raises(ValueError):
            bot.rename_chat(*bad)


def test_attach_repo_files_to_jira(tmp_path, monkeypatch):
    """Files are read from a branch at propose time, pinned to that commit, and uploaded only on Apply."""
    import subprocess
    from app import sources
    g = lambda *a, cwd: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)
    origin, clone = tmp_path / "origin", tmp_path / "clone"
    origin.mkdir()
    g("init", "-q", "-b", "develop", cwd=origin)
    (origin / "v1").mkdir(); (origin / "v2").mkdir()
    (origin / "v1/d.svg").write_text("<svg>1</svg>"); (origin / "v2/d.svg").write_text("<svg>2</svg>")
    (origin / "plan.pdf").write_bytes(b"%PDF\x00\xff")
    g("add", ".", cwd=origin); g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x", cwd=origin)
    g("branch", "feature_cooler", cwd=origin)
    g("clone", "-q", str(origin), str(clone), cwd=tmp_path)
    monkeypatch.setitem(sources.CODE, "VFARM EDGE", (clone, "develop"))
    botmcp.SID = "s9"
    with pytest.raises(ValueError, match="not in"):
        botmcp.t_propose_attach_jira("BHA-480", "VFARM EDGE", ["missing.svg"], "feature_cooler")
    with pytest.raises(ValueError, match="no branch"):
        botmcp.t_propose_attach_jira("BHA-480", "VFARM EDGE", ["plan.pdf"], "nope")
    aid = botmcp.t_propose_attach_jira("bha-480", "VFARM EDGE", ["v1/d.svg", "v2/d.svg", "plan.pdf"], "feature_cooler")["proposed"]
    x = db.get_doc("action", aid)[0]["args"]
    assert x["key"] == "BHA-480" and [f["name"] for f in x["files"]] == ["v1_d.svg", "v2_d.svg", "plan.pdf"]
    sent = []
    monkeypatch.setattr(sources, "jira_attach", lambda key, name, data, mime: sent.append((key, name, data, mime)) or [{"file": name, "kb": 0}])
    real_run = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: None if "app.jira" in cmd else real_run(cmd, **k))  # no Jira refresh
    bot.apply_action(aid, "apply")
    assert sent == [("BHA-480", "v1_d.svg", b"<svg>1</svg>", "image/svg+xml"), ("BHA-480", "v2_d.svg", b"<svg>2</svg>", "image/svg+xml"),
                    ("BHA-480", "plan.pdf", b"%PDF\x00\xff", "application/pdf")]
    assert db.get_doc("action", aid)[0]["result"]["attached"][2] == {"file": "plan.pdf", "kb": 0}


def test_bot_adds_and_edits_notes_only_on_apply():
    from app import notes
    botmcp.SID = "s10"
    with pytest.raises(ValueError):
        botmcp.t_propose_add_note("", "  ")
    aid = botmcp.t_propose_add_note("BHA-562 - About and How to do", "About the task:\nx\n\nHow to do the task:\ny")["proposed"]
    assert notes.all_() == []                                     # nothing until Apply
    bot.apply_action(aid, "apply")
    nid = db.get_doc("action", aid)[0]["result"]["note"]
    assert botmcp.t_list_notes()[0] == {"id": nid, "title": "BHA-562 - About and How to do", "updated": notes.all_()[0]["updated"]}
    eid = botmcp.t_propose_edit_note(nid, "new text")["proposed"]  # empty title keeps the name
    bot.apply_action(eid, "apply")
    assert botmcp.t_get_note(nid)["text"] == "new text" and botmcp.t_get_note(nid)["title"] == "BHA-562 - About and How to do"
    with pytest.raises(ValueError):
        botmcp.t_propose_edit_note("nope", "x")


def test_git_reads_any_branch_and_changes_only_on_apply(tmp_path, monkeypatch):
    """git_read refuses writes; propose_git runs nothing until Apply, then runs in a throwaway worktree and pushes."""
    import subprocess
    from app import sources
    g = lambda *a, cwd: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)
    origin, clone = tmp_path / "origin.git", tmp_path / "clone"
    seed = tmp_path / "seed"; seed.mkdir()
    g("init", "-q", "-b", "develop", cwd=seed); (seed / "a.txt").write_text("1")
    g("add", ".", cwd=seed); g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "first", cwd=seed)
    g("clone", "-q", "--bare", str(seed), str(origin), cwd=tmp_path); g("clone", "-q", str(origin), str(clone), cwd=tmp_path)
    g("config", "user.name", "t", cwd=clone); g("config", "user.email", "t@t", cwd=clone)
    monkeypatch.setitem(sources.CODE, "VFARM EDGE", (clone, "develop"))
    assert "first" in sources.git_read("VFARM EDGE", ["log", "--oneline", "origin/develop"])["out"]
    for bad in (["push", "origin", "x"], ["log", "--output=/tmp/x"], ["grep", "-O", "x"]):
        with pytest.raises(ValueError):
            sources.git_read("VFARM EDGE", bad)
    with pytest.raises(ValueError):
        sources.gh_read("VFARM EDGE", ["pr", "merge", "1"])
    with pytest.raises(ValueError):
        sources.gh_read("VFARM EDGE", ["api", "-X", "POST", "repos/{repo}/pulls"])
    with pytest.raises(ValueError):
        botmcp.t_propose_git("VFARM EDGE", ["rm -rf /"])
    botmcp.SID = "s11"
    aid = botmcp.t_propose_git("VFARM EDGE", ["git switch -c docs/x", "git commit -q --allow-empty -m 'report'",
                                              "git push -q -u origin docs/x"])["proposed"]
    assert "docs/x" not in sources.git_read("VFARM EDGE", ["for-each-ref", "refs/remotes"])["out"]  # nothing yet
    bot.apply_action(aid, "apply")
    r = db.get_doc("action", aid)[0]["result"]
    assert r["ok"] and [s["exit"] for s in r["steps"]] == [0, 0, 0]
    assert "report" in sources.git_read("VFARM EDGE", ["log", "-1", "--format=%s", "origin/docs/x"])["out"]
    assert sources.git_read("VFARM EDGE", ["status", "--short"])["out"] == ""        # the clone itself is untouched
    assert len(subprocess.run(["git", "-C", str(clone), "worktree", "list"], capture_output=True, text=True).stdout.splitlines()) == 1
    bid = botmcp.t_propose_git("VFARM EDGE", ["git cherry-pick deadbeef", "git push origin HEAD:docs/y"])["proposed"]
    bot.apply_action(bid, "apply")
    r = db.get_doc("action", bid)[0]["result"]
    assert not r["ok"] and len(r["steps"]) == 1                                      # stops at the failing step
