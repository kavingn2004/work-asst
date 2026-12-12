"""Per-person settings, read from .env (copy .env.example). A real environment variable wins over .env.

Every setting has a default (Kavin's setup), so an empty .env still runs. Someone else sets their own values in .env
instead of editing code. Restart the service after a change: systemctl --user restart work-asst
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = Path(os.environ.get("WA_ENV", ROOT / ".env"))


def parse(path):
    """KEY=value lines; # comments; quotes around a value are dropped."""
    out = {}
    if Path(path).exists():
        for line in Path(path).read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


_ENV = {**parse(ENV), **os.environ}


def get(key, default=""):
    return (_ENV.get(key) or "").strip() or default


def items(key, default):
    """'NAME=value, NAME=value' -> {NAME: value}, in order."""
    return {k.strip(): v.strip() for k, v in (p.split("=", 1) for p in get(key, default).split(",") if "=" in p)}


def words(key, default):
    """'a, b, c' -> ('a', 'b', 'c')"""
    return tuple(w.strip() for w in get(key, default).split(",") if w.strip())


def on(key, default=True):
    return get(key, "1" if default else "0").lower() not in ("0", "no", "off", "false")
