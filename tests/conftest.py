"""Every test gets its own empty database: no test can read or write data/work.db."""
import pytest

from app import db, loops, uploads


@pytest.fixture(autouse=True)
def own_db(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(db, "DB", path)
    monkeypatch.setattr(loops, "LOOPS", path)
    monkeypatch.setattr(uploads, "UPLOADS", tmp_path / "uploads")
    monkeypatch.setenv("WA_NO_DRIVE", "1")
    return path
