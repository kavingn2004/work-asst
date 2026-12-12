"""work asst: drafts tabs (as draft_ui.py) and a Loops tab over data/loops.json, on 127.0.0.1:8765.

Run:  python3 -m app.server        (port from WA_PORT; draft paths from WA_*_DRAFT; data in WA_DB, default data/work.db)
Nothing is sent anywhere from this page.
"""
import html
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import urllib.parse
import urllib.request
from urllib.parse import parse_qs, quote, urlencode, urlparse

# systemd starts us without ~/.local/bin, where git-lfs lives; vfarm-edge checkouts fail without it
os.environ["PATH"] = f"{Path.home() / '.local/bin'}:{os.environ.get('PATH', '')}"

from app import bot, config, db, drafts, jira, loops, notes, projects, pull, reminders, repos, routine, slack, sources, uploads

HISTORY = drafts.History(drafts.FILES)
# Threads of this server; loops.locked() is what keeps the separate pull timer process out.
LOCK = threading.Lock()
CHIPS = [("all", "All"), ("overdue", "Overdue"), ("today", "Today"), ("urgent", "Urgent"), ("later", "Later"), ("closed", "Closed")]
EDIT_KEYS = {"id", "due", "urgent", "about", "how_to_close", "close_msg"}
esc = html.escape
ROOT = Path(__file__).resolve().parent.parent
_VENV_PY = ROOT / ".venv" / "bin" / "python"
# Same command the 15-min timer runs; the venv has websocket-client, the page's python may not.
PULL_CMD = [str(_VENV_PY if _VENV_PY.exists() else sys.executable), "-m", "app.pull"]
CDP = slack.CDP
# Open buttons may only send Chrome to these sites (the loop record, its Slack thread, the dashboard).
OPEN_HOSTS = ("slack.com", "airtable.com", urlparse(pull.DASH).hostname, "atlassian.net")
# Addresses of the React page (it routes them itself); "/" with ?f=… is still the old HTML page.
PAGES = {"/home", "/bha", "/jira", "/stacx", "/loops", "/tasks", "/bot", "/today", "/notes"} | {"/" + repos.slug(n) for n in repos.REPOS}
WEB = Path(os.environ.get("WA_WEB", Path(__file__).resolve().parent.parent / "web" / "dist"))  # built React page

CSS = """
:root{--bg:#f4f5f7;--card:#fff;--fg:#1c1e21;--mut:#6b7280;--bd:#e3e5e8;--acc:#2563eb;--acc-fg:#fff;--dan:#dc2626;--code:#f7f8fa;--sh:0 1px 2px rgba(0,0,0,.05),0 2px 8px rgba(0,0,0,.04)}
@media (prefers-color-scheme:dark){:root{--bg:#111316;--card:#1a1d21;--fg:#e6e8eb;--mut:#9aa1ab;--bd:#2a2e34;--acc:#3b82f6;--dan:#f87171;--code:#15181c;--sh:none}}
*{box-sizing:border-box} html,body{overflow-x:hidden} [hidden]{display:none!important}
body{margin:0;font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;background:var(--bg);color:var(--fg)}
.top{position:sticky;top:0;z-index:5;background:var(--card);border-bottom:1px solid var(--bd)}
.wrap{max-width:900px;margin:0 auto;padding:0 16px}
.brand{display:flex;flex-wrap:wrap;gap:4px 12px;align-items:baseline;justify-content:space-between;padding:12px 0 4px}
.brand b{font-size:17px} .brand span{color:var(--mut);font-size:13px}
.tabs{display:flex;gap:4px;overflow-x:auto;max-width:100%}
.tab{display:flex;gap:8px;align-items:center;padding:10px 14px;color:var(--mut);text-decoration:none;border-bottom:2px solid transparent;white-space:nowrap;font-weight:500}
.tab:hover{color:var(--fg)} .tab.on{color:var(--acc);border-bottom-color:var(--acc)}
.n{font-size:12px;min-width:20px;text-align:center;padding:1px 7px;border-radius:10px;background:var(--bg);color:var(--mut)}
.tab.on .n{background:var(--acc);color:var(--acc-fg)}
.pullst{font-size:12.5px;color:var(--mut);padding:6px 0 8px} .pullst.bad{color:var(--dan);font-weight:600}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:18px 0 6px}
.bar h1{font-size:20px;margin:0;flex:1}
form{margin:0}
.btn{font:inherit;font-size:13px;padding:6px 12px;border-radius:7px;border:1px solid var(--bd);background:var(--card);color:var(--fg);cursor:pointer;text-decoration:none;display:inline-block}
.btn:hover:not(:disabled){border-color:var(--mut)} .btn:disabled{opacity:.4;cursor:default}
.btn.primary{background:var(--acc);border-color:var(--acc);color:var(--acc-fg)}
.btn.danger{color:var(--dan)} .btn.danger:hover:not(:disabled){border-color:var(--dan)}
.btn.solid-danger{background:var(--dan);border-color:var(--dan);color:#fff}
.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;margin:14px 0;box-shadow:var(--sh);overflow:hidden}
.card header{display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--bd)}
.ttl{flex:1;min-width:0} .ttl h2{font-size:15px;margin:0;overflow-wrap:anywhere} .meta{font-size:12px;color:var(--mut)}
.acts{display:flex;flex-wrap:wrap;gap:6px}
pre{margin:0;padding:14px 16px;white-space:pre-wrap;overflow-wrap:anywhere;font:13.5px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--code)}
.ed{padding:12px 16px;background:var(--code)}
textarea,input[type=text],input[type=date],input[type=search]{font:inherit;font-size:14px;padding:7px 10px;border:1px solid var(--bd);border-radius:8px;background:var(--card);color:var(--fg);max-width:100%}
textarea{width:100%;font:13.5px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;resize:vertical}
textarea:focus,input:focus{outline:2px solid var(--acc);outline-offset:-1px}
.row{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:8px} .hint{font-size:12px;color:var(--mut);margin-left:auto}
.empty{text-align:center;color:var(--mut);padding:60px 16px;border:1px dashed var(--bd);border-radius:12px;margin-top:14px}
.empty .big{font-size:17px;color:var(--fg);margin-bottom:6px} code{font-size:13px;overflow-wrap:anywhere}
#toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%) translateY(20px);opacity:0;transition:.2s;background:var(--fg);color:var(--bg);padding:8px 16px;border-radius:8px;font-size:14px;pointer-events:none}
#toast.show{opacity:1;transform:translateX(-50%)}
.ov{position:fixed;inset:0;z-index:20;display:flex;align-items:center;justify-content:center;padding:16px;background:rgba(0,0,0,.45);opacity:0;pointer-events:none;transition:opacity .15s}
.ov.show{opacity:1;pointer-events:auto}
.dlg{width:100%;max-width:400px;background:var(--card);color:var(--fg);border:1px solid var(--bd);border-radius:14px;padding:20px;box-shadow:0 10px 40px rgba(0,0,0,.25)}
.dlg h3{margin:0 0 6px;font-size:17px} .dlg p{margin:0 0 18px;color:var(--mut)} .dlg .row{justify-content:flex-end;margin:0}
.due{display:inline-block;font-size:12px;font-weight:600;padding:1px 8px;border-radius:10px;background:var(--bg);color:var(--mut);margin-bottom:4px}
.card.late{border-color:var(--dan)} .card.late .due{background:var(--dan);color:#fff}
.card.today{border-color:var(--acc)} .card.today .due{background:var(--acc);color:var(--acc-fg)}
.overdue{--st:#dc2626} .today{--st:#ea580c} .urgent{--st:#ca8a04} .later{--st:#16a34a} .closed{--st:#6b7280} .all{--st:var(--mut)}
.card.w{border-left:6px solid var(--st)}
.pill{display:inline-block;font-size:12px;font-weight:700;padding:2px 10px;border-radius:10px;background:var(--st);color:#fff}
.tag{display:inline-block;font-size:11px;font-weight:600;padding:1px 7px;border-radius:8px;border:1px solid var(--bd);color:var(--mut);text-transform:uppercase;letter-spacing:.03em}
.sid{font:12px ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--mut);margin-left:6px}
.blk{padding:10px 16px;border-top:1px solid var(--bd)} .blk pre{padding:6px 0 0;background:none}
.blk.how{background:color-mix(in srgb,var(--st) 6%,transparent)} .blk.cls{background:var(--code)}
.lbl{display:flex;align-items:center;gap:10px;font-size:12px;font-weight:700;color:var(--mut)}
.confirm{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:10px 16px;border-top:1px solid var(--bd);background:color-mix(in srgb,var(--dan) 8%,var(--card))}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0 8px}
.chip{font-size:13px;padding:5px 14px;border-radius:16px;border:1px solid var(--st);background:var(--card);color:var(--fg);text-decoration:none}
.chip b{color:var(--st)} .chip.on{background:var(--st);color:#fff} .chip.on b{color:#fff}
#q{width:100%;margin:4px 0 2px}
details.add{background:var(--card);border:1px solid var(--bd);border-radius:12px;margin:14px 0;padding:0 16px}
details.add summary{cursor:pointer;padding:10px 0;font-weight:600;color:var(--acc)}
details.add form{padding:0 0 14px} .grid{display:grid;gap:8px} .grid label{font-size:12px;font-weight:700;color:var(--mut)}
.chk{display:flex;align-items:center;gap:6px;font-size:14px}
"""

JS = """
function toast(t){const e=document.getElementById('toast');e.textContent=t;e.classList.add('show');clearTimeout(e._t);e._t=setTimeout(()=>e.classList.remove('show'),1400)}
function edit(n){const f=document.getElementById('e'+n),p=document.getElementById('s'+n);
  f.hidden=!f.hidden;if(p)p.hidden=!f.hidden;if(!f.hidden){const t=f.querySelector('textarea');t.focus();t.setSelectionRange(0,0)}}
function copy(n,b){const old=b.textContent;navigator.clipboard.writeText(document.getElementById('s'+n).innerText)
  .then(()=>{toast('Copied');b.textContent='Copied ✓';setTimeout(()=>b.textContent=old,1400)},()=>toast('Copy failed'))}
function done(n,show){document.getElementById('d'+n).hidden=!show;if(show)document.querySelector('#d'+n+' .solid-danger').focus()}
function search(q){q=q.trim().toLowerCase();document.querySelectorAll('.card.w').forEach(c=>c.hidden=!!q&&!c.dataset.search.includes(q))}
let pend=null;const ov=document.getElementById('ov');
function closeDlg(){ov.classList.remove('show');pend=null}
document.querySelectorAll('form[data-confirm]').forEach(f=>f.addEventListener('submit',e=>{
  if(f._ok)return;e.preventDefault();pend=f;
  document.getElementById('dm').textContent=f.dataset.confirm;
  document.getElementById('dok').textContent=f.dataset.ok||'OK';
  ov.classList.add('show');document.getElementById('dno').focus()}));
document.getElementById('dok').onclick=()=>{const f=pend;closeDlg();if(f){f._ok=true;f.submit()}};
document.getElementById('dno').onclick=closeDlg;
ov.addEventListener('click',e=>{if(e.target===ov)closeDlg()});
document.addEventListener('keydown',e=>{
  if(ov.classList.contains('show')&&e.key==='Escape'){closeDlg();return}
  const t=e.target,f=t.form;
  if(e.key==='Escape'){const c=t.closest&&t.closest('.confirm');if(c){c.hidden=true;return}}
  if(!f)return;
  if(e.key==='Enter'&&(e.ctrlKey||e.metaKey)){if(f.reportValidity())f.submit();return}
  if(e.key==='Escape'){if(f.classList.contains('ed'))edit(f.id.slice(1));else{const d=f.closest('details');if(d)d.open=false}}});
"""


def _count(f):
    ls, secs = drafts.parse(drafts.read(f))
    return sum(1 for _, _, b, e in secs if "\n".join(ls[b:e]).strip())


def _when_pulled(at):
    t = datetime.fromisoformat(at)
    return t.strftime("%H:%M" if t.date() == date.today() else "%d %b %H:%M")


def pull_line(meta):
    lp = meta.get("last_pull")
    if not lp:
        return '<div class="pullst">Not pulled yet</div>'
    if lp.get("ok"):
        return (f'<div class="pullst">Last pull: {esc(_when_pulled(lp["at"]))}, ok, '
                f'{lp.get("loops", 0)} loops, {lp.get("watches", 0)} watches</div>')
    return f'<div class="pullst bad">Last pull failed: {esc(lp.get("reason", ""))} · {esc(_when_pulled(lp["at"]))}</div>'


def shell(tab, title, body, data):
    tabs = "".join(f'<a href="/?f={k}" class="tab{" on" if k == tab else ""}">{esc(t)}<span class="n">{_count(f)}</span></a>'
                   for k, (t, f) in drafts.FILES.items())
    n_open = sum(1 for i in data["items"].values() if not i.get("closed"))
    tabs += f'<a href="/?f=loops" class="tab{" on" if tab == "loops" else ""}">Loops<span class="n">{n_open}</span></a>'
    extra = pull_line(data["meta"]) if tab == "loops" else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} · work asst</title><style>{CSS}</style></head><body>
<div class="top"><div class="wrap">
  <div class="brand"><b>work asst</b><span>ready to paste · nothing is sent from here</span></div>
  <nav class="tabs">{tabs}</nav>{extra}
</div></div>
<main class="wrap">{body}</main>
<div id="toast" role="status">Copied</div>
<div class="ov" id="ov" role="dialog" aria-modal="true" aria-labelledby="dt"><div class="dlg">
  <h3 id="dt">Are you sure?</h3><p id="dm"></p>
  <div class="row"><button class="btn" id="dno">Cancel</button><button class="btn solid-danger" id="dok">OK</button></div>
</div></div>
<script>{JS}</script></body></html>"""


def drafts_page(tab, data):
    title_, draft = drafts.FILES[tab]
    undo, redo = HISTORY.undo_stack[tab], HISTORY.redo_stack[tab]
    hid = f'<input type="hidden" name="f" value="{tab}">'
    lines, sections = drafts.parse(drafts.read(draft))
    seen = drafts.stamp(tab, draft, [s[0] for s in sections])
    cards = []
    for n, (title, _, body_start, end) in enumerate(sections):
        body = "\n".join(lines[body_start:end]).strip()
        if not body:
            continue  # file title, nothing to copy
        meta = f"{body.count(chr(10)) + 1} lines · {len(body)} chars"
        due, state = drafts.due_badge(title)
        gen = "Generated " + drafts.when(seen.get(title)) + " · " if seen.get(title) else ""
        cards.append(f"""
<section class="card{" " + state if state else ""}">
  <header>
    <div class="ttl">{f'<span class="due">{esc(due)}</span>' if due else ""}<h2>{esc(title)}</h2><span class="meta">{gen}{meta}</span></div>
    <div class="acts">
      <button class="btn primary" onclick="copy({n},this)">Copy</button>
      <button class="btn" onclick="edit({n})">Edit</button>
      <form method="post" action="/clear" data-confirm="Clear this section?" data-ok="Clear">
        {hid}<input type="hidden" name="i" value="{n}"><button class="btn danger">Clear</button></form>
    </div>
  </header>
  <pre id="s{n}">{esc(body)}</pre>
  <form id="e{n}" class="ed" method="post" action="/edit" hidden>
    {hid}<input type="hidden" name="i" value="{n}">
    <textarea name="body" rows="{min(body.count(chr(10)) + 3, 30)}">{esc(body)}</textarea>
    <div class="row"><button class="btn primary">Save</button><button type="button" class="btn" onclick="edit({n})">Cancel</button>
    <span class="hint">Ctrl+Enter to save · Esc to cancel</span></div></form>
</section>""")
    has = lines != [""]
    empty = f"""<div class="empty"><div class="big">Nothing here yet</div>
<div>Drafts written to <code>{esc(str(draft).replace(str(Path.home()), "~"))}</code> show up on this tab.</div></div>"""
    body = f"""<div class="bar"><h1>{esc(title_)}</h1>
  <form method="post" action="/undo">{hid}<button class="btn" {'' if undo else 'disabled'}>↶ Undo{f" ({len(undo)})" if undo else ""}</button></form>
  <form method="post" action="/redo">{hid}<button class="btn" {'' if redo else 'disabled'}>↷ Redo{f" ({len(redo)})" if redo else ""}</button></form>
  <form method="post" action="/clearall" data-confirm="Clear ALL sections from {esc(draft.name)}? Undo can bring them back." data-ok="Clear all">{hid}<button class="btn danger" {'' if has else 'disabled'}>Clear all</button></form>
  <form method="post" action="/forget" data-confirm="Forget undo history? Cleared sections cannot come back after this." data-ok="Forget">{hid}<button class="btn" title="Forget undo history" {'' if undo or redo else 'disabled'}>Forget history</button></form>
</div>
{''.join(cards) or empty}"""
    return shell(tab, title_, body, data)


def _block(cls, label, text, extra=""):
    return f'<div class="blk {cls}"><div class="lbl">{label}{extra}</div><pre>{esc(text)}</pre></div>' if text else ""


def loop_card(n, it, today):
    st = loops.state(it, today)
    sid = loops.short_id(it["id"])
    due = it.get("due")
    due_txt = (date.fromisoformat(due).strftime("%a %d %b") + " · " + loops.when_text(it, today)) if due else "No due date"
    link = it.get("link") or ""
    open_btn = (f'<a class="btn" href="{esc(link)}" target="_blank" rel="noopener noreferrer">Open</a>'
                if link.startswith(("https://", "http://")) else "")
    copy_btn = f' <button class="btn primary" onclick="copy({n},this)">Copy close msg</button>' if it.get("close_msg") else ""
    close = (f'<div class="blk cls"><div class="lbl">Close msg{copy_btn}</div><pre id="s{n}">{esc(it["close_msg"])}</pre></div>'
             if it.get("close_msg") else "")
    search = " ".join([it["id"], sid, it.get("title") or "", it.get("about") or "", it.get("how_to_close") or "",
                       it.get("close_msg") or "", it.get("kind") or ""]).lower()
    idf = f'<input type="hidden" name="id" value="{esc(it["id"])}">'
    done_btn = "" if it.get("closed") else f'<button class="btn danger" onclick="done({n},true)">Done</button>'
    rows = lambda s: min((s or "").count("\n") + 3, 20)  # noqa: E731
    return f"""
<section class="card w {st}" data-search="{esc(search)}">
  <header>
    <div class="ttl"><span class="pill">{st.capitalize()}</span> <span class="tag">{esc(it.get("kind") or "loop")}</span>
      <h2>{esc(it.get("title") or it["id"])}<span class="sid">{esc(sid)}</span></h2>
      <span class="meta">{esc(due_txt)}{" · " + esc(it["status"]) if it.get("status") else ""}</span></div>
    <div class="acts"><button class="btn" onclick="edit({n})">Edit</button>{done_btn}{open_btn}</div>
  </header>
  <div class="confirm" id="d{n}" hidden><span>Mark this done? It stays in the file, under Closed.</span>
    <form method="post" action="/loops/done">{idf}<button class="btn solid-danger">Yes, done</button></form>
    <button class="btn" onclick="done({n},false)">Cancel</button></div>
  {_block("", "About loop", it.get("about"))}{_block("how", "How to close", it.get("how_to_close"))}{close}
  <form id="e{n}" class="ed grid" method="post" action="/loops/edit" hidden>{idf}
    <label>About loop<textarea name="about" rows="{rows(it.get("about"))}">{esc(it.get("about") or "")}</textarea></label>
    <label>How to close<textarea name="how_to_close" rows="{rows(it.get("how_to_close"))}">{esc(it.get("how_to_close") or "")}</textarea></label>
    <label>Close msg<textarea name="close_msg" rows="{rows(it.get("close_msg"))}">{esc(it.get("close_msg") or "")}</textarea></label>
    <div class="row"><label>Due <input type="date" name="due" value="{esc(due or "")}"></label>
      <label class="chk"><input type="checkbox" name="urgent" value="1"{" checked" if it.get("urgent") else ""}> Urgent</label></div>
    <div class="row"><button class="btn primary">Save</button><button type="button" class="btn" onclick="edit({n})">Cancel</button>
      <span class="hint">Ctrl+Enter to save · Esc to cancel</span></div></form>
</section>"""


def loops_page(data, chip):
    today = date.today()
    items = sorted(data["items"].values(), key=lambda i: loops.sort_key(i, today))
    states = [(i, loops.state(i, today)) for i in items]
    counts = {k: sum(1 for _, s in states if s == k) for k, _ in CHIPS}
    counts["all"] = sum(1 for _, s in states if s != "closed")
    chips = "".join(f'<a class="chip {k}{" on" if k == chip else ""}" href="/?{urlencode({"f": "loops", "s": k})}">{lab} <b>{counts[k]}</b></a>'
                    for k, lab in CHIPS)
    shown = [i for i, s in states if (s != "closed" if chip == "all" else s == chip)]
    cards = "".join(loop_card(n, it, today) for n, it in enumerate(shown)) or \
        '<div class="empty"><div class="big">Nothing under this filter</div></div>'
    add = """<details class="add"><summary>Add loop</summary>
<form method="post" action="/loops/add" class="grid">
  <label>Title<input type="text" name="title" required placeholder="e.g. L4WA – Stage 1 record"></label>
  <div class="row"><label>Due <input type="date" name="due"></label>
    <label class="chk"><input type="checkbox" name="urgent" value="1"> Urgent</label></div>
  <label>About loop<textarea name="about" rows="3" placeholder="what it is, ids (LOOP-…, DW-…), links"></textarea></label>
  <label>How to close<textarea name="how_to_close" rows="2"></textarea></label>
  <label>Close msg<textarea name="close_msg" rows="2"></textarea></label>
  <div class="row"><button class="btn primary">Add</button><span class="hint">Ctrl+Enter to add · Esc to close</span></div>
</form></details>"""
    body = f"""<div class="bar"><h1>Loops &amp; watches</h1></div>
<div class="chips">{chips}</div>
<input id="q" type="search" placeholder="Search id, short id or text" oninput="search(this.value)" aria-label="Search loops">
{add}{cards}"""
    return shell("loops", "Loops", body, data)


def cleanup_today(today):
    """Tasks finished today that are a clean-up, not today's work: idle for over 30 days before, or idle for over 14 days
    and closed in a batch (5 or more within 10 minutes). Uses the history table for each task's version before today."""
    from datetime import datetime as _dt
    day = today.isoformat()
    done_today = [t for t in jira.load()["issues"] if (t.get("resolved") or "")[:10] == day]
    times = sorted(_dt.fromisoformat(t["resolved"][:16]) for t in done_today)
    def in_batch(t):
        at = _dt.fromisoformat(t["resolved"][:16])
        return sum(1 for x in times if abs((x - at).total_seconds()) <= 600) >= 5
    out = []
    with db.reader() as con:
        for t in done_today if con else []:
            row = con.execute("SELECT body FROM history WHERE kind = 'jira' AND id = ? AND substr(at, 1, 10) < ? ORDER BY n DESC LIMIT 1",
                              (t["key"], day)).fetchone()
            last = (json.loads(row[0]) if row and row[0] else {}).get("updated") or ""
            idle = (today - date.fromisoformat(last[:10])).days if last else 0
            if idle > 30 or (idle > 14 and in_batch(t)):
                out.append(t["key"])
    return out


def api_state():
    """Everything the React page shows, with state rules computed here so they live in one place."""
    today = date.today()
    out = {"today": today.isoformat(), "drafts": {}, "loops": []}
    for tab, (title, f) in drafts.FILES.items():
        lines, sections = drafts.parse(drafts.read(f))
        seen = drafts.stamp(tab, f, [s[0] for s in sections])
        secs = []
        for i, (t, _, b, e) in enumerate(sections):
            body = "\n".join(lines[b:e]).strip()
            if body:
                due, st = drafts.due_badge(t)
                secs.append({"i": i, "title": t, "body": body, "generated": seen.get(t), "due": due, "state": st})
        out["drafts"][tab] = {"title": title, "path": str(f).replace(str(Path.home()), "~"), "sections": secs,
                              "undo": len(HISTORY.undo_stack[tab]), "redo": len(HISTORY.redo_stack[tab])}
    data = loops.load()
    for it in sorted(data["items"].values(), key=lambda i: loops.sort_key(i, today)):
        out["loops"].append(dict(it, state=loops.state(it, today), short_id=loops.short_id(it["id"]),
                                 when=loops.when_text(it, today)))
    out["last_pull"] = data["meta"].get("last_pull")
    j = jira.load()
    out["jira"] = {"issues": j["issues"], "team": j["team"], "last_pull": j["meta"].get("last_pull"), "login": jira.login_status()}
    out["projects"] = projects.load()
    out["project_words"] = repos.WORDS  # Jira tab grouping, in match order
    out["repos"] = repos.load()
    out["reminders"] = reminders.all_()
    out["notes"] = notes.all_()
    out["routine_done"] = routine.done_on(today)
    out["routine_tasks"] = routine.tasks_on(today)
    # today's changes from the history table, for the Today page ("what I've done today")
    with db.reader() as con:
        rows = con.execute("SELECT at, kind, id, op FROM history WHERE substr(at, 1, 10) = ? AND kind IN ('draft', 'item', 'project') "
                           "ORDER BY n", (today.isoformat(),)).fetchall() if con else []
    out["today_changes"] = [{"at": a, "kind": k, "id": i, "op": o} for a, k, i, o in rows]
    out["jira_cleanup_today"] = cleanup_today(today)
    out["pending_actions"] = [{"id": a["id"], "sid": a["sid"], "type": a["type"]}
                              for a in db.get_all("action").values() if a["status"] == "pending"]
    return out


def slack_web_url(url):
    """archives/C/p<ts> shows Slack's "open the app" page in a browser; messages/C/convo/C-<ts> opens the thread."""
    m = re.fullmatch(r"(https://[a-z0-9-]+\.slack\.com)/archives/([A-Z0-9]+)/p(\d{10})(\d{6})(?:\?.*)?", url)
    return f"{m[1]}/messages/{m[2]}/convo/{m[2]}-{m[3]}.{m[4]}" if m else url


def navigate_tab(tab, url):
    """Load url in an already open tab (same Slack or dashboard tab, no new tab). False if it could not."""
    try:
        import websocket  # lazy: in the venv the service runs in
        ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=5)
    except Exception:
        return False
    try:
        ws.send(json.dumps({"id": 1, "method": "Page.navigate", "params": {"url": url}}))
        while json.loads(ws.recv()).get("id") != 1:
            pass
        return True
    except Exception:
        return False
    finally:
        ws.close()


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        """The work asst page (X-WA) gets the reason as one plain line, not an HTML error page."""
        if self.headers and self.headers.get("X-WA"):
            body = (message or self.responses.get(code, ("error",))[0]).encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        return super().send_error(code, message, explain)

    def _json(self, obj):
        return self._send(200, json.dumps(obj, ensure_ascii=False).encode(), "application/json")

    def _redirect(self, tab):
        if self.headers.get("X-WA"):  # React page: no redirect, it reloads /api/state itself
            self.send_response(204)
            return self.end_headers()
        self.send_response(303)
        self.send_header("Location", f"/?f={tab}")
        self.end_headers()

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/api/loops.json":  # read-only view for a chat agent, same shape as the old loops.json
            return self._send(200, (json.dumps(loops.load(), sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode(),
                              "application/json")
        if url.path == "/api/bot":
            return self._json(bot.chats())
        if url.path.startswith("/api/bot/"):
            c = bot.get_chat(url.path.rsplit("/", 1)[1])
            return self._json(c) if c else self.send_error(404)
        if url.path == "/api/desk":
            return self._json({"on": desk_on()})
        if url.path == "/api/state":
            return self._send(200, json.dumps(api_state()).encode(), "application/json")
        if (url.path in PAGES or url.path == "/" and not url.query) and (WEB / "index.html").exists():
            return self._send(200, (WEB / "index.html").read_bytes())
        if url.path.startswith("/files/"):  # an uploaded file (bot attachment or loop proof), viewed from the page
            try:
                f = uploads.path_of(urllib.parse.unquote(url.path[len("/files/"):]))
            except ValueError:
                return self.send_error(404)
            return self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")
        if url.path == "/favicon.svg" and (WEB / "favicon.svg").is_file():
            return self._send(200, (WEB / "favicon.svg").read_bytes(), "image/svg+xml")
        if url.path.startswith("/assets/"):
            f = (WEB / url.path.lstrip("/")).resolve()
            if not f.is_relative_to(WEB.resolve() / "assets") or not f.is_file():
                return self.send_error(404)
            return self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")
        if url.path != "/":
            return self.send_error(404)
        q = parse_qs(url.query)
        tab, chip = q.get("f", ["bha"])[0], q.get("s", ["all"])[0]
        if tab not in drafts.FILES and tab != "loops" or chip not in dict(CHIPS):
            return self.send_error(400, "unknown tab")
        data = loops.load()
        page = loops_page(data, chip) if tab == "loops" else drafts_page(tab, data)
        self._send(200, page.encode())

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        if self.path in ("/upload/bot", "/tasks/attach", "/loops/proof"):
            if not self.headers.get("X-WA"):  # only the work asst page may upload
                return self.send_error(403, "not from the work asst page")
            if n > uploads.MAX_BYTES + 65536:
                return self.send_error(413, "file too large (25 MB max)")
            try:
                fields, files = uploads.parse_multipart(self.headers.get("Content-Type", ""), self.rfile.read(n))
                if not files:
                    raise ValueError("no file")
                return self._json(self.upload(fields, files))
            except (ValueError, KeyError, OSError) as e:
                return self.send_error(400, str(e)[:200])
        if self.path == "/pull":
            self.rfile.read(n)
            return self.pull()
        if self.path == "/jira/login":
            # X-WA is a custom header: a page on another site cannot send it, so it cannot swap the token or site
            if not self.headers.get("X-WA"):
                return self.send_error(403, "not from the work asst page")
            form = parse_qs(self.rfile.read(n).decode(), keep_blank_values=True)
            try:
                with LOCK:
                    jira.save_login(*(form.get(k, [""])[0] for k in ("site", "email", "token")))
            except ValueError as e:
                return self.send_error(400, str(e))
            subprocess.run([PULL_CMD[0], "-m", "app.jira"], cwd=ROOT, capture_output=True, timeout=60, env={**os.environ, "WA_DB": str(loops.LOOPS)})  # sync now with it
            self.send_response(204)
            return self.end_headers()
        if self.path == "/loops/proof/drive":  # retry the Drive copy of a loop's proof files
            if not self.headers.get("X-WA"):
                return self.send_error(403, "not from the work asst page")
            from app import drive
            item = parse_qs(self.rfile.read(n).decode()).get("id", [""])[0]
            threading.Thread(target=drive.sync, args=(item,), daemon=True).start()
            self.send_response(204)
            return self.end_headers()
        if self.path == "/routine/task":
            if not self.headers.get("X-WA"):
                return self.send_error(403, "not from the work asst page")
            try:
                f = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}
                return self._json(routine.set_task(f.get("key", ""), f.get("add", "1") == "1"))
            except ValueError as e:
                return self.send_error(400, str(e))
        if self.path == "/desk/toggle":  # the WA logo floating over the whole desktop (scripts/desk.py)
            if not self.headers.get("X-WA"):
                return self.send_error(403, "not from the work asst page")
            on = parse_qs(self.rfile.read(n).decode()).get("on", [""])[0] == "1"
            subprocess.run(["systemctl", "--user", "enable" if on else "disable", "--now", DESK], capture_output=True, timeout=30)
            return self._json({"on": desk_on()})
        if self.path == "/routine/toggle":
            if not self.headers.get("X-WA"):
                return self.send_error(403, "not from the work asst page")
            try:
                item = parse_qs(self.rfile.read(n).decode()).get("item", [""])[0]
                return self._json(routine.toggle(item))
            except ValueError as e:
                return self.send_error(400, str(e))
        if self.path in ("/reminders/add", "/reminders/done", "/reminders/delete"):
            if not self.headers.get("X-WA"):
                return self.send_error(403, "not from the work asst page")
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode(), keep_blank_values=True).items()}
            try:
                if self.path == "/reminders/add":
                    return self._json(reminders.add(form.get("text", ""), form.get("at", ""), form.get("repeat", "none")))
                if self.path == "/reminders/done":
                    return self._json(reminders.done(form.get("id", "")))
                reminders.delete(form.get("id", ""))
                return self._json({"ok": True})
            except ValueError as e:
                return self.send_error(400, str(e)[:200])
        if self.path in ("/notes/save", "/notes/delete", "/notes/move"):
            if not self.headers.get("X-WA"):
                return self.send_error(403, "not from the work asst page")
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode(), keep_blank_values=True).items()}
            try:
                if self.path == "/notes/save":
                    return self._json(notes.save(form.get("text", ""), form.get("id", ""), form.get("title", "")))
                if self.path == "/notes/move":
                    return self._json(notes.move(form.get("id", ""), form.get("way", "")))
                notes.delete(form.get("id", ""))
                return self._json({"ok": True})
            except ValueError as e:
                return self.send_error(400, str(e)[:200])
        if self.path in ("/bot/send", "/bot/action", "/bot/delete", "/bot/stop", "/bot/rename"):
            if not self.headers.get("X-WA"):  # only the work asst page may start the bot or apply its changes
                return self.send_error(403, "not from the work asst page")
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode(), keep_blank_values=True).items()}
            try:
                if self.path == "/bot/send":
                    files = json.loads(form.get("files") or "[]")
                    return self._json({"id": bot.send(form.get("id") or None, form.get("text", ""), files=files)})
                if self.path == "/bot/action":
                    return self._json(bot.apply_action(form.get("id", ""), form.get("decision", "")))
                if self.path == "/bot/rename":
                    bot.rename_chat(form.get("id", ""), form.get("title", ""))
                    return self._json({"ok": True})
                if self.path == "/bot/stop":
                    bot.stop(form.get("id", ""))
                    return self._json({"ok": True})
                bot.delete_chat(form.get("id", ""))
                return self._json({"ok": True})
            except (ValueError, KeyError, IndexError) as e:
                return self.send_error(400, str(e)[:200])
            except Exception as e:  # e.g. Jira refused: say so instead of dropping the request
                return self.send_error(502, f"{type(e).__name__}: {e}"[:300])
        if self.path == "/projects/edit":
            if not self.headers.get("X-WA"):
                return self.send_error(403, "not from the work asst page")
            form = parse_qs(self.rfile.read(n).decode(), keep_blank_values=True)
            try:
                projects.save_one(form.get("project", [""])[0],
                                  {k: v[0].replace("\r\n", "\n") for k, v in form.items() if k != "project"}, "owner")
            except ValueError as e:
                return self.send_error(400, str(e))
            self.send_response(204)
            return self.end_headers()
        if self.path == "/open":
            return self.open_in_chrome(parse_qs(self.rfile.read(n).decode()).get("url", [""])[0])
        form = parse_qs(self.rfile.read(n).decode(), keep_blank_values=True)
        val = lambda k: form.get(k, [""])[0].replace("\r\n", "\n").strip()  # noqa: E731
        if self.path.startswith("/loops/"):
            return self.loops_post(form, val)
        tab = val("f") or "bha"
        if tab not in drafts.FILES:
            return self.send_error(400, "unknown tab")
        f = drafts.FILES[tab][1]
        with LOCK:
            if self.path == "/add":
                title, due = val("title"), val("due")
                if not title or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
                    return self.send_error(400, "title and due date needed")
                HISTORY.push(tab, drafts.read(f))
                urgent = " - urgent" if form.get("urgent") else ""
                drafts.add_section(f, f"{title}{urgent} - due {due}",
                                   f"About loop:\n{val('ask') or val('body') or '-'}\n\nHow to close:\n{val('how')}\n\nClose msg:\n{val('reply')}")
            elif self.path == "/forget":
                HISTORY.forget(tab)
            elif self.path == "/undo":
                HISTORY.undo(tab, f)
            elif self.path == "/redo":
                HISTORY.redo(tab, f)
            elif self.path == "/clearall":
                if drafts.read(f):
                    HISTORY.push(tab, drafts.read(f))
                    drafts.clear_all(f)
            elif self.path in ("/clear", "/edit"):
                before = drafts.read(f)
                try:
                    if self.path == "/clear":
                        drafts.clear_section(f, form["i"][0])
                    else:
                        drafts.edit_section(f, form["i"][0], form.get("body", [""])[0])
                except (KeyError, ValueError, IndexError):
                    return self.send_error(400, "unknown section")
                HISTORY.push(tab, before)
            else:
                return self.send_error(404)
        self._redirect(tab)

    def open_in_chrome(self, url):
        """Open a link as a new tab in the debug-port Chrome (signed in to BHA Slack), not the default browser."""
        u = urlparse(url)
        if u.scheme != "https" or not any(u.hostname == h or (u.hostname or "").endswith("." + h) for h in OPEN_HOSTS):
            return self.send_error(400, "link not allowed")
        url = slack_web_url(url)
        try:
            tabs = json.load(urllib.request.urlopen(f"{CDP}/json", timeout=5))
            site = "slack.com" if (u.hostname or "").endswith("slack.com") else u.hostname
            tab = next((t for t in tabs if t.get("type") == "page" and (urlparse(t.get("url", "")).hostname or "").endswith(site)), None)
            if tab is None or not navigate_tab(tab, url):
                req = urllib.request.Request(f"{CDP}/json/new?{quote(url, safe=':/?&=#%.-_~')}", method="PUT")
                tab = json.load(urllib.request.urlopen(req, timeout=5))
            urllib.request.urlopen(f"{CDP}/json/activate/{tab['id']}", timeout=5)
        except (OSError, ValueError, KeyError):
            return self.send_error(503, "debug Chrome not running")
        self.send_response(204)
        self.end_headers()

    def upload(self, fields, files):
        if self.path == "/upload/bot":  # WA Bot attachments: stored here, read by the bot from data/uploads/bot
            return [uploads.save("bot", name, data) for name, data, _ in files]
        if self.path == "/tasks/attach":  # owner confirmed on the page: this sends the file to the Jira task
            return [sources.jira_attach(fields.get("key", ""), name, data, mime) for name, data, mime in files]
        # loop proof: kept with the loop in work asst
        with LOCK, loops.locked():
            data = loops.load()
            it = data["items"][fields.get("id", "")]
            folder = "loops/" + re.sub(r"[^A-Za-z0-9-]", "_", it["id"])
            saved = [uploads.save(folder, name, b) for name, b, _ in files]
            it["proof"] = (it.get("proof") or []) + saved
            loops.save(data)
        from app import drive  # then copy them to the Drive folder in the background; the result shows on each file
        if not os.environ.get("WA_NO_DRIVE"):  # tests set this: they must never reach the real Chrome or Drive
            threading.Thread(target=drive.sync, args=(it["id"],), daemon=True).start()
        return saved

    def pull(self):
        """Pull now button: one read-only pull. A JSON copy of the loops is kept first, so a bad pull can be undone."""
        with LOCK:
            before = Path(loops.LOOPS).with_name("loops.before-pull.json")
            before.write_text(json.dumps(loops.load(), sort_keys=True, indent=2, ensure_ascii=False) + "\n")
            try:
                r = subprocess.run(PULL_CMD, cwd=ROOT, env={**os.environ, "WA_DB": str(loops.LOOPS)},
                                   capture_output=True, text=True, timeout=60)
                subprocess.run([PULL_CMD[0], "-m", "app.jira"], cwd=ROOT, capture_output=True, timeout=60, env={**os.environ, "WA_DB": str(loops.LOOPS)})  # its own error goes in jira.json
            except subprocess.TimeoutExpired:
                return self.send_error(504, "pull took over 60 s")
        if r.returncode:  # pull.run already wrote the reason into meta.last_pull; the page shows it
            return self._send(502, (r.stdout or r.stderr or "pull failed").strip()[-300:].encode(), "text/plain")
        self.send_response(204)
        self.end_headers()

    def loops_post(self, form, val):
        with LOCK, loops.locked():
            data = loops.load()
            try:
                if self.path == "/loops/add":
                    if not val("title"):
                        raise ValueError("title needed")
                    loops.add_manual(data, val("title"), val("due") or None, bool(form.get("urgent")), val("about"),
                                     val("how_to_close"), val("close_msg"), datetime.now())
                elif self.path == "/loops/edit":
                    if set(form) - EDIT_KEYS:
                        raise ValueError(f"not editable: {sorted(set(form) - EDIT_KEYS)}")
                    it = data["items"][val("id")]
                    fields = {"due": val("due") or None, "urgent": bool(form.get("urgent")),
                              "how_to_close": val("how_to_close"), "close_msg": val("close_msg")}
                    if "about" in form and val("about") != (it.get("about") or ""):
                        fields["about"] = val("about")  # only a real change freezes the pulled text
                    loops.edit_owner(data, val("id"), fields)
                elif self.path == "/loops/done":
                    loops.done(data, val("id"), datetime.now().astimezone())
                elif self.path == "/loops/undone":
                    loops.undone(data, val("id"))
                else:
                    return self.send_error(404)
            except (KeyError, ValueError) as e:
                return self.send_error(400, str(e)[:100])
            loops.save(data)
        self._redirect("loops")

    def log_message(self, *a):
        pass


def make_server(port=None):
    port = int(config.get("WA_PORT", "8765")) if port is None else port
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


DESK = "work-asst-desk.service"


def desk_on():
    return subprocess.run(["systemctl", "--user", "is-active", "--quiet", DESK], timeout=10).returncode == 0


def main():
    if "WA_DB" not in os.environ:
        print("imported from JSON:", db.import_json() or "nothing (database already has data)")
        drafts.migrate_times()  # switch day: copy ~/projects/bha/.draft_times.json once, if data/ has none
        drafts.import_txt()     # old ~/projects/bha/draft.txt etc., once, into empty draft tabs
    httpd = make_server()
    print(f"work asst on http://127.0.0.1:{httpd.server_address[1]}")
    httpd.serve_forever()


if __name__ == "__main__":
    main()
