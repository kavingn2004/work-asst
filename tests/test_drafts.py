"""Behaviour contract from draft_ui.py --check, plus the handler logic pulled out of it."""
from app import drafts

SAMPLE = "Top\n=====\n\n\nMORNING\n----------\nhi\n\n==========\nNov 10\n==========\nrule a\n"


def test_parse_both_header_styles():
    _, secs = drafts.parse(SAMPLE)
    assert [s[0] for s in secs] == ["MORNING", "Nov 10"]


def test_stamp_first_run_then_mtime(tmp_path):
    f, tp = tmp_path / "d.txt", tmp_path / "t.json"
    f.write_text(SAMPLE)
    assert drafts.stamp("x", f, ["A"], tp) == {"A": None}          # first run: time unknown
    s = drafts.stamp("x", f, ["A", "B"], tp)
    assert s["A"] is None and s["B"] == f.stat().st_mtime          # new draft: file time
    assert drafts.stamp("x", f, ["A", "B"], tp)["B"] == s["B"]     # same on reload
    assert drafts.when(s["B"]) and drafts.when(None) == ""


def test_due_badge():
    assert drafts.due_badge("X - due 2026-12-07", "2026-12-08") == ("Overdue · Mon 07 Dec", "late")
    assert drafts.due_badge("X - due 2026-12-07", "2026-12-07")[1] == "today"
    assert drafts.due_badge("X - due 2026-12-07", "2026-12-04") == ("Due Mon 07 Dec", "")
    assert drafts.due_badge("no date") == ("", "")


def test_urgency_states():
    assert drafts.urgency("X - due 2026-12-07", "2026-12-08")[0] == "late"
    assert drafts.urgency("X - due 2026-12-07", "2026-12-07")[0] == "today"
    assert drafts.urgency("X - due 2026-12-07", "2026-12-06")[0] == "urgent"
    assert drafts.urgency("X - urgent - due 2026-12-20", "2026-12-04")[0] == "urgent"
    assert drafts.urgency("X - due 2026-12-20", "2026-12-04")[:2] == ("later", "Sun 20 Dec")


def test_split_ask_reply():
    assert drafts.split_ask_reply("ASK:\nsend log\n\nREPLY:\ndone, link") == ("send log", "done, link")
    assert drafts.split_ask_reply("just the ask") == ("just the ask", "")


def test_split_parts():
    assert drafts.split_parts("About loop:\nA\n\nHow to close:\nB\n\nClose msg:\nC") == {"about": "A", "how": "B", "close": "C"}
    assert drafts.split_parts("ASK:\nA\nREPLY:\nC") == {"about": "A", "how": "", "close": "C"}


def test_add_section_on_top(tmp_path):
    f = tmp_path / "d.txt"
    f.write_text(SAMPLE)
    drafts.add_section(f, "New - due 2026-12-07", "owed")
    assert [s[0] for s in drafts.parse(drafts.read(f))[1]] == ["New - due 2026-12-07", "MORNING", "Nov 10"]


def test_edit_section_keeps_others(tmp_path):
    f = tmp_path / "d.txt"
    f.write_text(SAMPLE)
    drafts.edit_section(f, 0, "changed\r\nline 2")
    lines, secs = drafts.parse(drafts.read(f))
    assert [s[0] for s in secs] == ["MORNING", "Nov 10"]
    assert "\n".join(lines[secs[0][2]:secs[0][3]]).strip() == "changed\nline 2"
    assert "\n".join(lines[secs[1][2]:secs[1][3]]).strip() == "rule a"
    assert drafts.read(f).startswith("Top\n=====\n")


def test_clear_section_only_that(tmp_path):
    f = tmp_path / "d.txt"
    f.write_text(SAMPLE)
    drafts.clear_section(f, 0)
    assert [s[0] for s in drafts.parse(drafts.read(f))[1]] == ["Nov 10"]
    assert drafts.read(f) == "Top\n=====\n\n\n==========\nNov 10\n==========\nrule a\n"


def test_clear_all(tmp_path):
    f = tmp_path / "d.txt"
    f.write_text(SAMPLE)
    drafts.clear_all(f)
    assert drafts.read(f) == ""


def test_undo_redo_exact_text(tmp_path):
    f = tmp_path / "d.txt"
    f.write_text(SAMPLE)
    h = drafts.History(["bha"])
    h.push("bha", drafts.read(f))
    drafts.clear_section(f, 1)
    after = drafts.read(f)
    h.undo("bha", f)
    assert drafts.read(f) == SAMPLE
    h.redo("bha", f)
    assert drafts.read(f) == after
    h.undo("bha", f)
    h.forget("bha")
    assert h.undo_stack["bha"] == [] and h.redo_stack["bha"] == []
    h.undo("bha", f)                       # nothing to undo: file unchanged
    assert drafts.read(f) == SAMPLE


def test_migrate_times_once(tmp_path):
    from app import db
    old, new = tmp_path / "old.json", tmp_path / "w.db"
    old.write_text('{"bha": {"A": 1}}')
    assert drafts.migrate_times(old, new) is True
    assert db.get_meta("draft_times", None, new) == {"bha": {"A": 1}}
    old.write_text('{"bha": {"A": 2}}')
    assert drafts.migrate_times(old, new) is False         # already there: not copied again
    assert db.get_meta("draft_times", None, new) == {"bha": {"A": 1}}
    assert old.exists()                                     # original never deleted
    assert drafts.migrate_times(tmp_path / "missing.json", tmp_path / "x.db") is False


def test_db_drafts_roundtrip_cli_and_import(tmp_path, capsys):
    f = drafts.DbFile("bha")
    assert f.read_text() == ""
    drafts.add_section(f, "Morning", "hello")
    drafts.add_section(f, "Evening", "bye")
    assert [t for t, *_ in drafts.parse(f.read_text())[1]] == ["Evening", "Morning"]
    drafts.edit_section(f, 1, "hello again")
    assert drafts.main(["show", "bha", "1"]) == 0 and capsys.readouterr().out.strip() == "hello again"
    assert drafts.main(["clear", "bha", "0"]) == 0
    assert [t for t, *_ in drafts.parse(f.read_text())[1]] == ["Morning"]
    old = tmp_path / "jira_draft.txt"
    old.write_text("==========\nBHA-1\n==========\n\ncomment\n")
    assert drafts.import_txt({"jira": old}) == {"jira": len(old.read_text())}
    assert drafts.DbFile("jira").read_text() == old.read_text()
    assert drafts.import_txt({"jira": old}) == {}            # already has text: not imported twice
