"""Every test gets its own empty database and .env: no test can read or write data/work.db or the real .env."""
import os
import tempfile
from pathlib import Path

# Set before any app module is imported: config and jira read WA_ENV at import time.
TEST_ENV = str(Path(tempfile.mkdtemp(prefix="wa-test-env-")) / ".env")
os.environ["WA_ENV"] = TEST_ENV

import pytest  # noqa: E402

from app import config, db, jira, loops, uploads  # noqa: E402


@pytest.fixture(autouse=True)
def own_db(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(db, "DB", path)
    monkeypatch.setattr(loops, "LOOPS", path)
    monkeypatch.setattr(uploads, "UPLOADS", tmp_path / "uploads")
    monkeypatch.setenv("WA_NO_DRIVE", "1")
    real = config.ROOT / ".env"
    assert Path(jira.ENV) != real and config.ENV != real, "tests must never use the real .env"
    return path
