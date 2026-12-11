import pytest

from app import notes


def test_add_edit_delete():
    a = notes.save("buy RO water")
    b = notes.save("pH 4 buffer")
    assert {n["text"] for n in notes.all_()} == {"buy RO water", "pH 4 buffer"}
    assert notes.save("buy RO water 45 L", a["id"])["id"] == a["id"]
    assert {n["text"] for n in notes.all_()} == {"buy RO water 45 L", "pH 4 buffer"}
    notes.delete(b["id"])
    assert [n["id"] for n in notes.all_()] == [a["id"]]
    assert notes.save("", a["id"])["text"] == ""                       # an open note may be emptied
    assert notes.save("", "", "Shopping")["title"] == "Shopping"        # a name alone starts a note
    assert notes.save("text", a["id"], "  RO plan ")["title"] == "RO plan"
    for bad in (("",), ("x" * 200_001,), ("x", "nope"), ("x", "", "n" * 121)):
        with pytest.raises(ValueError):
            notes.save(*bad)


def test_move_up_down_and_new_on_top():
    a, b, c = notes.save("a"), notes.save("b"), notes.save("c")          # newest on top: c b a
    ids = lambda: [n["id"] for n in notes.all_()]
    assert ids() == [c["id"], b["id"], a["id"]]
    assert notes.move(a["id"], "up") == [c["id"], a["id"], b["id"]] == ids()
    notes.save("a edited", a["id"])                                       # editing keeps the place
    assert ids() == [c["id"], a["id"], b["id"]]
    assert notes.move(c["id"], "up") == ids()                             # already first: no change
    d = notes.save("d")                                                   # a new note goes on top
    assert ids()[0] == d["id"]
    with pytest.raises(ValueError):
        notes.move(a["id"], "left")
    with pytest.raises(ValueError):
        notes.move("nope", "up")
