"""Read-only pull of the owner's loops and decision watches from the BHA dashboard, through his
logged-in Chrome (CDP, WA_CDP in .env). GET only: no POST, no click, no navigation.

Normaliser written from the dashboard's TypeScript types; UNVERIFIED until real samples are in
data/pull_sample/ (see its README).

Run:  .venv/bin/python -m app.pull
      python3 -m app.pull --dry-run --from-samples data/pull_sample   (prints the merge, saves nothing)
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from app import config, loops, slack

DASH = config.get("WA_DASHBOARD", "https://dashboard.bhanetwork.org").rstrip("/")
# blockers: the Income Board's "Blocked by" / "Unblocks on" per loop; extra, so a failure there does not fail the pull
ROUTES = ("/api/open-loops", "/api/bays/decision-watches", "/api/income-board/blockers")
URLS = tuple(DASH + r for r in ROUTES)
OWNER_BUILDER = config.get("WA_LOOP_OWNER", "kavin")        # a loop's "owner" on the dashboard
OWNER_SLACK = config.get("WA_SLACK_USER_ID", "U0BNQGG020Y")  # a watch's owner_user_id
FETCH = "fetch({url},{{credentials:'include',redirect:'manual'}}).then(async r=>({{status:r.status,type:r.type,text:await r.text()}}))"


NOT_LOGGED_IN = "not logged in to the dashboard: sign in again in the debug Chrome's dashboard tab, then pull again"


class PullError(Exception):
    pass


def check_url(url):
    # Never /api/records/loops: in the dashboard (server/src/index.ts ~2372) it is a POST that creates a loop.
    if "/api/records/loops" in url or url not in URLS:
        raise PullError(f"refused URL: {url}")


def _rows(data, key, route):
    if not isinstance(data, dict) or not isinstance(data.get(key), list):
        raise PullError(f"unexpected shape: {route}")
    return data[key]


def blockers(data):
    """{loop_id: {blocked_by, unblock_date}} from /api/income-board/blockers ({} if unreadable)."""
    rows = data.get("rows") if isinstance(data, dict) else None
    return {r["loop_id"]: {"blocked_by": r.get("blocked_by"), "unblock_date": r.get("unblock_date")}
            for r in rows or [] if isinstance(r, dict) and r.get("loop_id")}


def normalise_loops(data, blocked=None):
    blocked = blocked or {}
    return [{**blocked.get(r.get("loop_id"), {}), "id": r.get("loop_id") or "AT-" + r["id"], "kind": "loop", "source": "dashboard",
             "title": r.get("title"), "status": r.get("status"), "raised": (r.get("raised_at") or "")[:10] or None,
             "link": (r.get("airtable") or {}).get("url"), "about": r.get("note") or "", "watch": None,
             "slack": (r.get("source") or {}).get("url") if (r.get("source") or {}).get("kind") == "slack" else None,
             "closed_on": r.get("closed_at")}  # the dashboard's own close time
            for r in _rows(data, "loops", ROUTES[0]) if r.get("owner") == OWNER_BUILDER]


def _mine(w):
    uid = w.get("owner_user_id")
    return uid == OWNER_SLACK or (not uid and re.search(re.escape(OWNER_BUILDER), w.get("owner_name") or "", re.I))


def normalise_watches(data):
    return [{"id": w["watch_id"], "kind": "watch", "source": "dashboard", "title": w.get("decision"),
             "status": w.get("status"), "raised": None, "link": None, "slack": w.get("thread_link"), "closed_on": w.get("closed_at"),
             "about": w.get("next_step") or "", "watch": w["watch_id"]}
            for w in _rows(data, "watches", ROUTES[1]) if _mine(w)]


def cdp_fetch_all(timeout=20):
    """{route: (status, response type, text)} fetched inside the logged-in dashboard tab."""
    try:
        tabs = json.load(urllib.request.urlopen(f"{slack.CDP}/json", timeout=timeout))
    except (urllib.error.URLError, ConnectionError) as e:
        raise PullError(f"Chrome not running with its debug port at {slack.CDP}") from e
    tab = next((t for t in tabs if t.get("type") == "page" and t.get("url", "").startswith(DASH)), None)
    if tab is None:
        raise PullError("no dashboard tab open")
    import websocket  # lazy: only the venv has websocket-client
    try:
        ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=timeout)
    except ConnectionError as e:
        raise PullError(f"Chrome not running with its debug port at {slack.CDP}") from e
    out, n = {}, 0

    def ask(url):
        nonlocal n
        n += 1
        ws.send(json.dumps({"id": n, "method": "Runtime.evaluate", "params": {
            "expression": FETCH.format(url=json.dumps(url)), "awaitPromise": True, "returnByValue": True}}))
        while True:
            msg = json.loads(ws.recv())
            if msg.get("id") == n:
                return msg  # skip CDP events

    def reason(msg):
        res = msg.get("result") or {}
        if "error" in msg:
            return (msg["error"].get("message") or "error")[:120]
        d = res.get("exceptionDetails")
        return ((d.get("exception") or {}).get("description") or d.get("text") or "error").split("\n")[0][:120] if d else ""

    try:
        for route, url in zip(ROUTES, URLS):
            check_url(url)
            msg = ask(url)
            if reason(msg):  # the tab may be mid-navigation or waking up: one more try after a short wait
                time.sleep(3)
                msg = ask(url)
            if reason(msg) and route == ROUTES[2]:
                continue  # blockers are extra: the loops still pull without them
            if reason(msg):
                raise PullError(f"fetch failed in the dashboard tab for {route}: {reason(msg)}. "
                                "Reload the dashboard tab in the debug Chrome, then pull again")
            v = msg["result"]["result"]["value"]
            out[route] = (v["status"], v["type"], v["text"])
    except (TimeoutError, websocket.WebSocketTimeoutException) as e:
        raise PullError(f"timeout after {timeout} s") from e
    finally:
        ws.close()
    return out


def _parse(result):
    bodies = {}
    for route in ROUTES[:2]:
        status, rtype, text = result[route]
        if status in (401, 403) or rtype == "opaqueredirect" or 300 <= status < 400:
            raise PullError(NOT_LOGGED_IN)
        if status != 200:
            raise PullError(f"HTTP {status} from {route}")
        try:
            bodies[route] = json.loads(text)
        except ValueError:
            raise PullError(f"not JSON from {route}") from None
    status, _, text = result.get(ROUTES[2], (0, "", ""))
    try:
        blocked = blockers(json.loads(text)) if status == 200 else {}
    except ValueError:
        blocked = {}
    return normalise_loops(bodies[ROUTES[0]], blocked), normalise_watches(bodies[ROUTES[1]])


def run(path=None, fetcher=cdp_fetch_all, now=None):
    """Pull and merge. Any failure keeps the items as they were and records the reason. Exit code."""
    path = Path(path or loops.LOOPS)
    at = now or datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        result, err = fetcher(), None  # network first, outside the lock: a page Save never waits on it
    except Exception as e:
        result, err = None, e
    with loops.locked(path):
        return _apply(path, at, result, err)


def _apply(path, at, result, err):
    data = loops.load(path)
    try:
        if err:
            raise err
        ls, ws = _parse(result)
        before = data["items"]
        data = loops.merge(data, ls + ws, at)
        # what this pull brought in, so the page can show it
        new = [{"id": i, "kind": it["kind"], "title": it.get("title") or ""} for i, it in data["items"].items() if i not in before]
        closed = [i for i, it in data["items"].items() if it.get("closed") and i in before and not before[i].get("closed")]
        data["meta"]["last_pull"] = {"at": at, "ok": True, "reason": "", "loops": len(ls), "watches": len(ws),
                                     "new": new, "closed": closed}
        code = 0
    except Exception as e:  # fail closed: old data kept, reason shown on the page
        data["meta"]["last_pull"] = {"at": at, "ok": False, "reason": str(e) if isinstance(e, PullError) else f"{type(e).__name__}: {e}"}
        code = 1
    loops.save(data, path)
    return code


def diff(before, after):
    """Ids added / updated / closed / reopened between two loops.json dicts."""
    b, a = before["items"], after["items"]
    out = {"added": [], "updated": [], "closed": [], "reopened": []}
    for id_, it in sorted(a.items()):
        old = b.get(id_)
        if old is None:
            out["added"].append(id_)
        elif it["closed"] and not old["closed"]:
            out["closed"].append(id_)
        elif old["closed"] and not it["closed"]:
            out["reopened"].append(id_)
        elif {k: v for k, v in it.items() if k != "last_pulled"} != {k: v for k, v in old.items() if k != "last_pulled"}:
            out["updated"].append(id_)
    return out


def dry_run(path, samples):
    samples = Path(samples)
    data = loops.load(path)
    result = {r: (200, "basic", (samples / f"{r.rsplit('/', 1)[1]}.json").read_text()) for r in ROUTES
              if (samples / f"{r.rsplit('/', 1)[1]}.json").exists()}
    ls, ws = _parse(result)
    after = loops.merge(data, ls + ws, datetime.now().astimezone().isoformat(timespec="seconds"))
    lines = [f"pulled: {len(ls)} loops, {len(ws)} watches (owner's rows)"]
    for k, ids in diff(data, after).items():
        lines.append(f"{k}: {len(ids)}")
        lines += [f"  {i}  [{after['items'][i]['source']}] {after['items'][i]['title']}" for i in ids]
    lines.append("dry run: nothing saved")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m app.pull")
    ap.add_argument("--dry-run", action="store_true", help="merge on a copy and print; save nothing")
    ap.add_argument("--from-samples", metavar="DIR", help="read open-loops.json and decision-watches.json from DIR")
    ap.add_argument("--loops", default=None, help="database file (default data/work.db or $WA_DB)")
    a = ap.parse_args(argv)
    if a.dry_run != bool(a.from_samples):
        ap.error("--dry-run and --from-samples go together")
    path = Path(a.loops or loops.LOOPS)
    if a.dry_run:
        print(dry_run(path, a.from_samples))
        return 0
    code = run(path)
    print(json.dumps(loops.load(path)["meta"]["last_pull"]))
    return code


if __name__ == "__main__":
    sys.exit(main())
