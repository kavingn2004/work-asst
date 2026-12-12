"""Read close replies for Done loops from their Slack threads, through the debug-port Chrome (signed in to BHA Slack).

Read only: it opens one background tab, loads each thread, reads the text, closes the tab. It never types or posts.
Run by the hourly timer right after app.pull, or by hand:  .venv/bin/python -m app.slack
A loop is read once (slack_checked is set); its Close msg is filled only when it is empty.
"""
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta

from app import config, loops

CDP = config.get("WA_CDP", "http://127.0.0.1:9222")   # the debug-port Chrome signed in to Slack and the dashboard
WORKSPACE = config.get("WA_SLACK_WORKSPACE", "https://bayshorizonnetwork.slack.com").rstrip("/")
ME = config.get("WA_SLACK_NAME", "Kavin")             # Slack display name starts with this
DAYS = 14               # only loops closed in the last two weeks
MAX_THREADS = 15        # per run, so one hour's run stays short
PANE = """(() => { const p = document.querySelector('[data-qa="threads_flexpane"]') || document.querySelector('.p-flexpane');
  return p ? p.innerText : ''; })()"""
# "<Name>\n  Nov 26th at 8:40 AM\n" (Slack puts non-breaking spaces before the date)
HEADER = re.compile(r"\n([A-Z][^\n]{1,40})\n[\s\xa0]*(?:APP|AGENT)?[\s\xa0]*"
                    r"(?:[A-Z][a-z]{2} \d+(?:st|nd|rd|th)?(?:, \d{4})? at |Today at |Yesterday at |[A-Z][a-z]+day at )[\d:]+ [AP]M\n")
TAIL = re.compile(r"(\n(Show more|\d+|Reply…|Also send to [^\n]*|\(edited\)))+\s*$")


def convo_url(slack):
    """archives/C/p<ts> shows Slack's "open the app" page; messages/C/convo/C-<ts> opens the thread in the browser."""
    m = re.fullmatch(r"(https://[a-z0-9-]+\.slack\.com)/archives/([A-Z0-9]+)/p(\d{10})(\d{6})(?:\?.*)?", slack or "")
    return f"{m[1]}/messages/{m[2]}/convo/{m[2]}-{m[3]}.{m[4]}" if m else None


def reply_for(text, loop_id):
    """My message in the thread that names this loop, else Bays' 'Closed' line for it. '' when neither is there."""
    code = loop_id[-4:]
    heads = list(HEADER.finditer(text))
    for k, h in enumerate(heads):
        if not h.group(1).startswith(ME):
            continue
        body = TAIL.sub("", text[h.end():heads[k + 1].start() if k + 1 < len(heads) else len(text)].strip()).strip()
        if loop_id in body or re.search(rf"\b{code}\b", body[:300]):
            return body
    m = re.search(rf"\n\s*Closed\s*\n(?:(?!\n\s*(?:Advanced|Opened)\s*\n).)*?{re.escape(loop_id)}\s*(?:\[[^\]]*\])?\s*[—-]\s*([^\n]+)",
                  text, re.S)
    return f"Closed by Bays: {m[1].strip()}" if m else ""


def todo(data, now):
    """Done loops with a Slack thread, closed lately on the dashboard (closed_on), not read before, Close msg empty."""
    since = (now - timedelta(days=DAYS)).isoformat()
    return [it for it in data["items"].values()
            if it.get("closed") and not it.get("close_msg") and not it.get("slack_checked")
            and convo_url(it.get("slack")) and (it.get("closed_on") or "") >= since][:MAX_THREADS]


class Tab:
    """One background tab in the debug Chrome, closed when done."""

    def __init__(self):
        import websocket  # lazy: only the venv has websocket-client
        self.websocket = websocket
        ver = json.load(urllib.request.urlopen(f"{CDP}/json/version", timeout=5))
        browser = websocket.create_connection(ver["webSocketDebuggerUrl"], timeout=20)
        try:
            browser.send(json.dumps({"id": 1, "method": "Target.createTarget", "params": {"url": "about:blank", "background": True}}))
            while (m := json.loads(browser.recv())).get("id") != 1:
                pass
        finally:
            browser.close()
        self.id = m["result"]["targetId"]
        tab = next(t for t in json.load(urllib.request.urlopen(f"{CDP}/json", timeout=5)) if t["id"] == self.id)
        self.ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=30)
        self.n = 0
        # A background tab is throttled and Slack stops rendering it; make it behave like the tab in front.
        self.call("Emulation.setFocusEmulationEnabled", enabled=True)
        self.call("Page.enable")
        self.call("Page.setWebLifecycleState", state="active")

    def call(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while (m := json.loads(self.ws.recv())).get("id") != self.n:
            pass
        return m.get("result", {})

    def thread_text(self, url, wait=60):
        self.call("Page.navigate", url=url)
        end = time.time() + wait
        while time.time() < end:
            time.sleep(1.5)
            text = self.call("Runtime.evaluate", expression=PANE, returnByValue=True).get("result", {}).get("value") or ""
            if len(text) > 200 and "Loading thread" not in text:
                time.sleep(2)  # let the last replies render
                return self.call("Runtime.evaluate", expression=PANE, returnByValue=True)["result"]["value"]
        return ""

    def close(self):
        """Never raises: a tab that is already gone must not throw away the replies read."""
        for step in (self.ws.close, lambda: urllib.request.urlopen(f"{CDP}/json/close/{self.id}", timeout=5)):
            try:
                step()
            except Exception:
                pass


def run(path=None, now=None):
    now = now or datetime.now().astimezone()
    items = todo(loops.load(path), now)
    if not items:
        print("slack: nothing to read")
        return 0
    found, texts = {}, {}
    tab = Tab()
    try:
        for it in items:
            url = convo_url(it["slack"])
            if url not in texts:
                texts[url] = tab.thread_text(url)
            found[it["id"]] = reply_for(texts[url], it["id"]) if texts[url] else None  # None: thread did not load
            print(f"  {it['id'][-4:]}: {'reply' if found[it['id']] else 'no reply' if texts[url] else 'did not load'}", flush=True)
    finally:
        tab.close()
    at = now.isoformat(timespec="seconds")
    with loops.locked(path):  # the page may have saved while the threads loaded
        data = loops.load(path)
        for id_, reply in found.items():
            it = data["items"].get(id_)
            if it is None or reply is None:
                continue  # did not load: try again next hour
            it["slack_checked"] = at
            if reply and not it.get("close_msg"):
                it["close_msg"] = reply
        loops.save(data, path)
    got = [i[-4:] for i, r in found.items() if r]
    print(f"slack: read {len(texts)} threads for {len(items)} loops; replies for {len(got)}: {', '.join(got) or '-'}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run())
    except OSError as e:  # Chrome not running with the debug port: nothing to do this hour
        print(f"slack: skipped, debug Chrome not reachable ({e})")
        sys.exit(0)
