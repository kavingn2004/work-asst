from datetime import date

import pytest

from app import routine


def test_toggle_per_day():
    d1, d2 = date(2026, 12, 6), date(2026, 12, 7)
    assert "stacx-mrg" in routine.toggle("stacx-mrg", d1)
    assert routine.done_on(d1).keys() == {"stacx-mrg"} and routine.done_on(d2) == {}   # a new day starts empty
    assert routine.toggle("stacx-mrg", d1) == {}                                       # second click undoes
    with pytest.raises(ValueError):
        routine.toggle("../x", d1)


def test_day_tasks():
    d = date(2026, 12, 7)
    assert routine.set_task("bha-463", True, d) == ["BHA-463"]
    assert routine.set_task("BHA-460", True, d) == ["BHA-463", "BHA-460"]
    assert routine.set_task("BHA-463", False, d) == ["BHA-460"] and routine.tasks_on(date(2026, 12, 8)) == []
    assert "task-bha-460" in routine.toggle("task-bha-460", d)        # tick key for a task item
    with pytest.raises(ValueError):
        routine.set_task("not a key", True, d)
