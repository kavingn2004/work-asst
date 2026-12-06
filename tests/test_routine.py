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
