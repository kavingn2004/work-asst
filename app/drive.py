"""Copy loop proof files into the owner's Google Drive folder through the debug-port Chrome (signed in to Google).

It opens the folder in a background tab, opens Drive's own "New -> File upload", hands the file to the file picker
through Chrome's debug protocol (no dialog is shown), and waits for Drive to say the upload is complete.
Shortcut: drives Drive's web page, so a Drive page change can break it; the error is kept on the file and shown.
"""
import json
import time

from app import config, loops, uploads

FOLDER = config.get("WA_DRIVE_FOLDER", "https://drive.google.com/drive/folders/12-QJZ3GSF2gxiUagLwlYpCDdOmOpAkYN")  # "Loops Proof"

CLICK_NEW = """(() => { const b = [...document.querySelectorAll('button,[role=button]')]
  .find(e => /^new$/i.test((e.getAttribute('aria-label') || e.innerText || '').trim()));
  if (!b) return 'no New button'; b.click(); return 'ok'; })()"""
CLICK_UPLOAD = """(() => { const m = [...document.querySelectorAll('[role=menuitem]')]
  .find(e => /^file upload/i.test(e.innerText.trim()));
  if (!m) return 'no File upload item'; m.click(); return 'ok'; })()"""
SIGNED_OUT = "!!document.querySelector('a[href*=\"ServiceLogin\"]') || /\\bSign in\\b/.test(document.body.innerText.slice(0, 300))"
DONE = "/upload(s)? complete/i.test(document.body.innerText)"


def upload(path, folder=FOLDER, wait=180):
    """Upload one local file into the Drive folder. Returns 'ok' or raises ValueError with the reason."""
    from app.sources import _tab
    tab = _tab()
    try:
        ev = lambda e: tab.call("Runtime.evaluate", expression=e, returnByValue=True).get("result", {}).get("value")  # noqa: E731
        tab.call("Page.enable")
        tab.call("DOM.enable")
        tab.call("Page.navigate", url=folder)
        time.sleep(7)
        if ev(SIGNED_OUT):
            raise ValueError("the debug Chrome is not signed in to Google: open drive.google.com there and sign in")
        tab.call("Page.setInterceptFileChooserDialog", enabled=True)
        for step in (CLICK_NEW, CLICK_UPLOAD):
            r = ev(step)
            if r != "ok":
                raise ValueError(f"Drive page changed: {r}")
            time.sleep(1.5)
        node = None
        end = time.time() + 15
        while node is None and time.time() < end:  # the picker event arrives on the tab's socket
            tab.ws.settimeout(max(1, end - time.time()))
            m = json.loads(tab.ws.recv())
            if m.get("method") == "Page.fileChooserOpened":
                node = m["params"].get("backendNodeId")
        if node is None:
            raise ValueError("Drive did not open its file picker")
        tab.call("DOM.setFileInputFiles", files=[str(path)], backendNodeId=node)
        end = time.time() + wait
        while time.time() < end:
            time.sleep(2)
            if ev(DONE):
                return "ok"
        raise ValueError("Drive did not report the upload as complete in time")
    finally:
        tab.close()


def sync(item_id, path=None):
    """Upload every proof file of one loop that is not on Drive yet; record the result on each file."""
    with loops.locked(path):
        files = [dict(f) for f in loops.load(path)["items"][item_id].get("proof") or [] if not f.get("drive")]
    results = {}
    for f in files:
        try:
            upload(uploads.path_of(f["file"]))
            results[f["file"]] = {"drive": time.strftime("%Y-%m-%dT%H:%M"), "drive_error": None}
        except (ValueError, OSError) as e:
            results[f["file"]] = {"drive": None, "drive_error": str(e)[:200]}
    with loops.locked(path):
        data = loops.load(path)
        for f in data["items"][item_id].get("proof") or []:
            f.update(results.get(f["file"], {}))
        loops.save(data, path)
    return results
