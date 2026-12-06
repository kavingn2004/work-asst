import pytest

from app import reminders


def test_add_done_repeat_delete():
    r = reminders.add("call vendor", "2026-12-04T15:00")                 # a Friday
    w = reminders.add("BHA eve check-in", "2026-12-04T20:00", "weekdays")
    assert [x["text"] for x in reminders.all_()] == ["call vendor", "BHA eve check-in"]
    assert reminders.done(r["id"])["done"] is True
    assert reminders.done(w["id"])["at"] == "2026-12-07T20:00"            # Friday -> Monday, same time
    reminders.delete(r["id"])
    assert [x["id"] for x in reminders.all_()] == [w["id"]]
    for bad in (("", "2026-12-04T15:00"), ("x", "tomorrow"), ("x", "2026-12-04T15:00", "daily")):
        with pytest.raises(ValueError):
            reminders.add(*bad)
