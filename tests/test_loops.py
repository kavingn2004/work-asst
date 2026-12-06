import json
import os
import re
from datetime import date, datetime
from pathlib import Path

import pytest

from app import drafts, loops

TODAY = date(2026, 12, 4)
NOW = "2026-12-04T10:00:00+05:30"
FIXTURE = Path(__file__).parent / "fixtures" / "followups.txt"


def item(**kw):
    base = {"id": "LOOP-1788044070645-018M", "closed": False, "due": None, "urgent": False}
    base.update(kw)
    return base


# ---- state, sort, when_text, short_id

@pytest.mark.parametrize("kw,expected", [
    ({"due": "2026-12-03"}, "overdue"),
    ({"due": "2026-12-04"}, "today"),
    ({"due": "2026-12-05"}, "urgent"),
    ({"due": "2026-12-06"}, "later"),
    ({"due": "2026-12-06", "urgent": True}, "urgent"),
    ({"urgent": True}, "urgent"),
    ({}, "later"),
    ({"due": "2026-12-01", "closed": True}, "closed"),
])
def test_state(kw, expected):
    assert loops.state(item(**kw), TODAY) == expected


def test_sort_order():
    items = [item(id="E", closed=True, due="2026-12-01"), item(id="D", due="2026-12-20"),
             item(id="C", urgent=True), item(id="B2", due="2026-12-04"), item(id="B1", due="2026-12-04"),
             item(id="A", due="2026-12-01"), item(id="F")]
    got = [i["id"] for i in sorted(items, key=lambda i: loops.sort_key(i, TODAY))]
    assert got == ["A", "B1", "B2", "C", "D", "F", "E"]


@pytest.mark.parametrize("due,text", [("2026-12-02", "2 days late"), ("2026-12-03", "1 day late"),
                                      ("2026-12-04", "due today"), ("2026-12-05", "tomorrow"),
                                      ("2026-12-07", "in 3 days"), (None, "No due date")])
def test_when_text(due, text):
    assert loops.when_text(item(due=due), TODAY) == text


def test_short_id():
    assert loops.short_id("LOOP-1788044070645-018M") == "018M"
    assert loops.short_id("DW-1793621770574-1G7A") == "1G7A"
    assert loops.short_id("FWSU") == "FWSU"
    assert loops.short_id("MAN-20261204100000") == "MAN-20261204100000"


# ---- is_open: one rule for every source

@pytest.mark.parametrize("status,is_open", [
    ("open", True), ("In Progress", True), ("watching", True), ("escalating", True),
    ("closed", False), ("answered", False), ("moved", False), ("escalated", False), ("cancelled", False),
    ("weird", False),
])
def test_is_open(status, is_open):
    assert loops.is_open(status) is is_open


# ---- merge

def pulled(id="LOOP-1788044070645-018M", status="open", **kw):
    p = {"id": id, "kind": "loop", "source": "dashboard", "title": "T", "status": status,
         "raised": "2026-08-20", "link": "https://x", "about": "note", "watch": None}
    p.update(kw)
    return p


def empty():
    return loops.load(Path("/nonexistent/loops.json"))


def test_merge_new_id_has_empty_owner_fields():
    d = loops.merge(empty(), [pulled()], NOW)
    it = d["items"]["LOOP-1788044070645-018M"]
    assert it["due"] is None and it["urgent"] is False and it["how_to_close"] == "" and it["close_msg"] == ""
    assert it["first_seen"] == NOW and it["last_pulled"] == NOW and it["source"] == "dashboard"
    assert it["closed"] is False and it["about"] == "note" and it["title"] == "T"


def test_merge_is_pure():
    d = empty()
    loops.merge(d, [pulled()], NOW)
    assert d["items"] == {}


def test_merge_updates_pulled_keeps_owner_fields():
    d = loops.merge(empty(), [pulled()], NOW)
    loops.edit_owner(d, "LOOP-1788044070645-018M", {"due": "2026-12-08", "urgent": True,
                                                     "how_to_close": "H", "close_msg": "C"})
    d = loops.merge(d, [pulled(title="T2")], "2026-12-04T10:15:00+05:30")
    it = d["items"]["LOOP-1788044070645-018M"]
    assert it["title"] == "T2" and it["due"] == "2026-12-08" and it["urgent"] is True
    assert it["how_to_close"] == "H" and it["close_msg"] == "C" and it["first_seen"] == NOW


def test_merge_about_overwritten_until_edited():
    d = loops.merge(empty(), [pulled()], NOW)
    d = loops.merge(d, [pulled(about="note 2")], NOW)
    assert d["items"]["LOOP-1788044070645-018M"]["about"] == "note 2"
    loops.edit_owner(d, "LOOP-1788044070645-018M", {"about": "mine"})
    d = loops.merge(d, [pulled(about="note 3")], NOW)
    it = d["items"]["LOOP-1788044070645-018M"]
    assert it["about"] == "mine" and it["about_edited"] is True


def test_merge_dashboard_id_gone_is_closed():
    d = loops.merge(empty(), [pulled()], NOW)
    d = loops.merge(d, [], "2026-12-04T11:00:00+05:30")
    it = d["items"]["LOOP-1788044070645-018M"]
    assert it["closed"] is True and it["closed_at"] == "2026-12-04T11:00:00+05:30"


def migrated_data():
    d = empty()
    for it in loops.migrate_followups(FIXTURE.read_text(), datetime(2026, 12, 4, 9)):
        d["items"][it["id"]] = it
    return d


def test_merge_migrated_id_gone_stays_open():
    d = loops.merge(migrated_data(), [], NOW)
    assert d["items"]["LOOP-1796320989163-FWSU"]["closed"] is False
    assert all(not i["closed"] for i in d["items"].values())


def test_merge_migrated_id_pulled_closed_is_closed():
    d = loops.merge(migrated_data(), [pulled("LOOP-1796320989163-FWSU", status="closed", title="Flash")], NOW)
    it = d["items"]["LOOP-1796320989163-FWSU"]
    assert it["closed"] is True and it["closed_at"] == NOW
    assert it["source"] == "migrated" and it["title"] == "Flash"
    assert it["due"] == "2026-12-04" and "LOOP-1796320989163-FWSU" in it["about"]   # migrated text kept


def test_merge_escalating_watch_stays_open_answered_closes():
    w1 = pulled("DW-1793621770574-1G7A", status="escalating", kind="watch", watch="DW-1793621770574-1G7A")
    w2 = pulled("DW-1793621770574-2XYZ", status="answered", kind="watch", watch="DW-1793621770574-2XYZ")
    d = loops.merge(empty(), [w1, w2], NOW)
    assert d["items"]["DW-1793621770574-1G7A"]["closed"] is False
    assert d["items"]["DW-1793621770574-2XYZ"]["closed"] is True
    assert d["items"]["DW-1793621770574-1G7A"]["kind"] == "watch"


def test_merge_reopens_when_dashboard_reopens():
    d = loops.merge(empty(), [pulled(status="closed")], NOW)
    d = loops.merge(d, [pulled(status="in progress")], NOW)
    it = d["items"]["LOOP-1788044070645-018M"]
    assert it["closed"] is False and it["closed_at"] is None


def test_merge_manual_item_survives_pull():
    d = empty()
    mid = loops.add_manual(d, "Mine", "2026-12-08", False, "a", "h", "c", datetime(2026, 12, 4, 9))
    d = loops.merge(d, [pulled()], NOW)
    assert d["items"][mid]["closed"] is False and d["items"][mid]["title"] == "Mine"


def test_merge_owner_done_stays_closed():
    d = loops.merge(empty(), [pulled()], NOW)
    loops.done(d, "LOOP-1788044070645-018M", datetime(2026, 12, 4, 10, 5))
    d = loops.merge(d, [pulled(status="open")], NOW)
    it = d["items"]["LOOP-1788044070645-018M"]
    assert it["closed"] is True and it["closed_by"] == "owner"


# ---- owner actions

def test_edit_owner_refuses_title():
    d = loops.merge(empty(), [pulled()], NOW)
    with pytest.raises(ValueError):
        loops.edit_owner(d, "LOOP-1788044070645-018M", {"title": "x"})
    with pytest.raises(ValueError):
        loops.edit_owner(d, "LOOP-1788044070645-018M", {"due": "next week"})
    assert d["items"]["LOOP-1788044070645-018M"]["title"] == "T"


def test_add_manual():
    d = empty()
    mid = loops.add_manual(d, "Mine", None, True, "a", "h", "c", datetime(2026, 12, 4, 9, 30, 5))
    assert mid == "MAN-20261204093005"
    it = d["items"][mid]
    assert it["source"] == "manual" and it["kind"] == "loop" and it["urgent"] is True
    assert (it["about"], it["how_to_close"], it["close_msg"]) == ("a", "h", "c")


def test_done_sets_closed():
    d = loops.merge(empty(), [pulled()], NOW)
    loops.done(d, "LOOP-1788044070645-018M", datetime(2026, 12, 4, 10, 5))
    it = d["items"]["LOOP-1788044070645-018M"]
    assert it["closed"] is True and it["closed_by"] == "owner" and it["closed_at"].startswith("2026-12-04T10:05")


# ---- load / save

def test_load_missing_gives_empty():
    assert empty() == {"meta": {"version": 1, "last_pull": None}, "items": {}}


def test_save_roundtrip_and_history(tmp_path):
    from app import db
    p = tmp_path / "w.db"
    d = {"meta": {"version": 1, "last_pull": None}, "items": {"b": {"id": "b", "z": 1, "a": "—"}}}
    loops.save(d, p)
    assert loops.load(p) == d
    loops.save(d, p)                       # nothing changed: nothing logged
    d["items"]["b"]["last_pulled"] = "2026-12-05T12:00"   # only the pull stamp moved: stored, not logged
    loops.save(d, p)
    assert loops.load(p)["items"]["b"]["last_pulled"] == "2026-12-05T12:00"
    d["items"]["b"]["z"] = 2
    loops.save(d, p)
    del d["items"]["b"]
    loops.save(d, p)
    with db.reader(p) as con:
        assert [r[0] for r in con.execute("SELECT op FROM history WHERE id = 'b' ORDER BY n")] == ["insert", "update", "delete"]


def test_failed_save_changes_nothing(tmp_path):
    p = tmp_path / "w.db"
    loops.save({"meta": {"version": 1}, "items": {"a": {"id": "a", "title": "old"}}}, p)
    with pytest.raises(RuntimeError):
        with loops.locked(p):
            d = loops.load(p)
            d["items"]["a"]["title"] = "new"
            loops.save(d, p)
            raise RuntimeError("crash half-way")
    assert loops.load(p)["items"]["a"]["title"] == "old"   # the whole transaction rolled back


# ---- migration

def test_migrate_fixture():
    text = FIXTURE.read_text()
    items = loops.migrate_followups(text, datetime(2026, 12, 4, 9))
    assert len(items) == 32
    assert len({i["id"] for i in items}) == 32
    full = [i for i in items if re.fullmatch(r"(LOOP|DW)-\d{13}-[A-Z0-9]{4}", i["id"])]
    man = [i for i in items if i["id"].startswith("MAN-")]
    assert len(full) == 31 and len(man) == 1
    assert man[0]["title"] == "Read the other 31 loops" and man[0]["due"] == "2026-12-05"
    assert all(i["source"] == "migrated" and i["about_edited"] is True and i["closed"] is False for i in items)
    assert all(i["kind"] == ("watch" if i["id"].startswith("DW-") else "loop") for i in items)

    lines, secs = drafts.parse(text)
    by_title = {}
    for title, _, b, e in secs:
        by_title[title] = drafts.split_parts("\n".join(lines[b:e]).strip())
    assert len(by_title) == 32
    urgent_titles = [t for t in by_title if " - urgent" in t]
    assert sum(i["urgent"] for i in items) == len(urgent_titles) == 16
    assert all(i["due"] and re.fullmatch(r"\d{4}-\d{2}-\d{2}", i["due"]) for i in items)

    def joined(parts):
        return sum(len(p["about"]) + len(p["how"]) + len(p["close"]) for p in parts)
    assert sum(len(i["about"]) + len(i["how_to_close"]) + len(i["close_msg"]) for i in items) == joined(by_title.values())

    fwsu = next(i for i in items if i["id"] == "LOOP-1796320989163-FWSU")
    assert fwsu["title"] == "Flash firmware 1.8.3" and fwsu["due"] == "2026-12-04" and fwsu["urgent"] is False
    kiosk = next(i for i in items if i["id"].endswith("-37U8"))
    assert kiosk["title"].startswith("LOOP-1791223536113-194I kiosk") and kiosk["urgent"] is True


def test_migrate_cli_writes_once():
    assert loops.main(["--migrate", str(FIXTURE)]) == 0
    assert len(loops.load()["items"]) == 32
    assert loops.main(["--migrate", str(FIXTURE)]) == 1          # has items: refused
    assert loops.main(["--migrate", str(FIXTURE), "--force"]) == 0
    assert len(loops.load()["items"]) == 32                       # same ids: nothing doubled


def test_undone_reopens_and_a_pull_does_not_close_it_again():
    from datetime import datetime
    from app import loops
    id_ = "LOOP-1700000000001-UND1"
    d = {"meta": {"version": 1, "last_pull": None}, "items": {id_: dict(loops._blank(id_, "loop", "dashboard", "x"), title="t")}}
    loops.done(d, id_, datetime.fromisoformat("2026-12-05T10:00:00+05:30"))
    loops.undone(d, id_)
    it = d["items"][id_]
    assert it["closed"] is False and it["closed_at"] is None and it["reopened_by"] == "owner"
    d = loops.merge(d, [{"id": id_, "kind": "loop", "title": "t", "status": "closed"}], "2026-12-05T11:00:00+05:30")
    assert d["items"][id_]["closed"] is False  # dashboard still says closed: owner's undo wins
    d = loops.merge(d, [], "2026-12-05T12:00:00+05:30")
    assert d["items"][id_]["closed"] is False  # gone from the pull: still open
    loops.done(d, id_, datetime.fromisoformat("2026-12-05T13:00:00+05:30"))
    assert d["items"][id_]["closed"] is True and d["items"][id_]["reopened_by"] is None
