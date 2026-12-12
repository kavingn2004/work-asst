import importlib

import pytest

from app import config


def test_env_file_then_real_env_and_list_formats(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text('# c\nWA_REPOS="A=o/a, B C=o/b"\nWA_GIT_LOGINS=x, y\nWA_GIT_APPLY=0\nWA_SLACK_NAME=Ann\n')
    monkeypatch.setenv("WA_ENV", str(f))
    monkeypatch.setenv("WA_SLACK_NAME", "Bob")  # the real environment wins
    importlib.reload(config)
    try:
        assert config.items("WA_REPOS", "") == {"A": "o/a", "B C": "o/b"}
        assert config.words("WA_GIT_LOGINS", "") == ("x", "y")
        assert config.on("WA_GIT_APPLY") is False and config.on("WA_NOT_SET") is True
        assert config.get("WA_SLACK_NAME") == "Bob" and config.get("WA_NOT_SET", "d") == "d"
    finally:
        monkeypatch.delenv("WA_ENV")
        importlib.reload(config)


def test_git_apply_off_refuses_changes(monkeypatch):
    from app import botmcp, sources
    monkeypatch.setattr(sources, "GIT_APPLY", False)
    with pytest.raises(ValueError, match="WA_GIT_APPLY"):
        sources.git_run("VFARM", ["git status"])
    with pytest.raises(ValueError, match="WA_GIT_APPLY"):
        botmcp.t_propose_git("VFARM", ["git status"])
