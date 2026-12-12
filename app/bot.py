"""The Bot page's engine: each message runs Claude CLI (`claude -p`, the owner's own Claude login, no API key).

Claude gets no built-in tools (--tools ""), only the work-asst MCP server (app/botmcp.py). It can read the database
and propose changes; a change happens only when the owner presses Apply (apply_action).
Chats are kind "chat" docs; proposed changes are kind "action" docs.
"""
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from app import config, db, drafts, loops, notes, projects, reminders, uploads

ROOT = Path(__file__).resolve().parent.parent
# The service's PATH may lack ~/.local/bin (where the CLI installs itself), so look there too.
CLAUDE = os.environ.get("WA_CLAUDE") or shutil.which("claude") or str(Path.home() / ".local/bin/claude")
OWNER = config.get("WA_OWNER_NAME", "Kavin")  # the person this work asst belongs to, as the bot calls them
TIMEOUT = 300
RUNS = {}  # chat id -> {"steps": [...], "started": t}; a chat is "running" while it is in here
LOCK = threading.Lock()

SYSTEM = """You are WA Bot, the work asst bot for Kavin (BHA vFarm builder, Stacx24). You answer using the work-asst tools
only. Sources:
- Stored (fast): loops and watches from the BHA engine dashboard, Jira tasks, project summaries and repo PRs, the
  BHA / Jira / Stacx drafts (search, list_*, get_*, history).
- Live (slower): Slack threads and channels in the BHA workspace (slack_thread, slack_channel), one Jira task in full
  with its comments (jira_issue), repo commits and pull requests (repo_log, pr_view), and the project code itself
  (code_list, code_search, read_file) for VFARM = bhavfarm, VFARM EDGE = vfarm-edge, RAG = bharag, develop branch.
  One loop or watch as the dashboard has it right now, with its Blocked By / Unblocks on (dashboard_loop). Stored loops
  are pulled hourly (each has last_pulled): to check a recent dashboard write (e.g. by Genie), use dashboard_loop.
Use the stored data first; go live when the question needs messages, comments or code. Call `today` when dates matter.
Rules:
- Look things up before answering; quote ids (e.g. 6K79, BHA-459) so Kavin can find them.
- You cannot change anything yourself. To add a draft, change a loop's how to close / about / close message / due date /
  urgent (propose_edit_loop), move a Jira task (propose_move_jira), set a reminder (propose_add_reminder), add or change a
  page on Notes (propose_add_note / propose_edit_note; one page per task when asked), mark something
  Done or update a project summary, call a propose_* tool. It queues the change for Kavin to Apply on the Bot page. Never say a change
  is done; say it is proposed and waiting for Apply.
- Every new Jira task needs its project: VFARM, VFARM EDGE, RAG or CRM (title starts with [TAG] -, plus the label), and
  its type label: Implementation, Plan, Documentation, Review, Reporting, Fixing or Physical. If either is not clear,
  ask Kavin before proposing. Never guess.
- Tasks in VFARM, VFARM EDGE, RAG and other non-CRM projects (not Physical ones) need three Jira comments, in any
  order: Repo & branch ("Repo & Brach: <repo> / <branch>"), "What have done:" with the work, and the git detail
  (branch / commit / PR / PR merged links, from repo_log and pr_view). CRM tasks take any comments; the rule does not
  apply to them. list_jira shows which are there (steps). Propose missing ones with propose_jira_comment;
  when all three are there the task is ready to move.
- Creating a Jira task (propose_create_jira, for Kavin or a teammate), moving one (propose_move_jira) and attaching repo
  files to one (propose_attach_jira, any branch) and git / gh changes (propose_git: branches, commits, push, PRs) are the
  only changes that reach outside work asst, and only after Kavin presses Apply. Read any git or GitHub state with
  git_read and gh_read (all branches, any PR, CI runs); when a PR or branch is missing, propose_git it instead of
  telling Kavin to run commands. Read anyone's tasks with jira_search. Nothing is ever sent to Slack or the dashboard. Check jira_transitions first when unsure of the status name.
- Drafts follow Kavin's formats (check-ins, close messages) from his instructions. Simple English, short sentences.
- Files Kavin attaches are listed in his message; open them with the Read tool (images, PDFs, text). You cannot read
  any other file.
- Keep answers short: lists over paragraphs."""


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def chats():
    """All chats, newest first, without their messages."""
    out = [{k: c[k] for k in ("id", "title", "created", "updated")} for c in db.get_all("chat").values()]
    return sorted(out, key=lambda c: c["updated"], reverse=True)


def get_chat(cid):
    c = db.get_doc("chat", cid)[0]
    if not c:
        return None
    acts = {a["id"]: a for a in db.get_all("action").values() if a["sid"] == cid}
    run = RUNS.get(cid)
    return {**c, "actions": acts, "running": bool(run), "live_steps": list(run["steps"]) if run else [],
            "started": run["started"] if run else None}


def rename_chat(cid, title):
    title = (title or "").strip()
    if not title or len(title) > 120:
        raise ValueError("chat name: 1 to 120 characters")
    with db.tx():
        chat = db.get_doc("chat", cid)[0]
        if not chat:
            raise ValueError("no such chat")
        chat["title"] = title
        db.put_doc("chat", cid, chat)


def delete_chat(cid):
    with db.tx():
        db.put_all("chat", {k: v for k, v in db.get_all("chat").items() if k != cid})
        db.put_all("action", {k: v for k, v in db.get_all("action").items() if v["sid"] != cid})


def _step(event):
    """One readable line per tool call in a stream-json event."""
    out = []
    msg = event.get("message") if isinstance(event, dict) else None
    for part in (msg.get("content") or [] if isinstance(msg, dict) else []):  # some events carry message as a string
        if isinstance(part, dict) and part.get("type") == "tool_use":
            name = part.get("name", "").split("__")[-1]
            args = ", ".join(f"{k}={str(v)[:40]}" for k, v in (part.get("input") or {}).items())
            out.append(f"{name}({args})")
    return out


def workdir(chat):
    """Where Claude runs. New chats run inside data/uploads/bot with the Read tool, so they can open attached files
    there and nothing else (Read outside the working folder needs a permission that -p mode never grants).
    Chats from before attachments keep their old folder (their Claude session lives there) and get no Read tool."""
    if chat.get("cwd") == "uploads":
        d = uploads.UPLOADS / "bot"
        d.mkdir(parents=True, exist_ok=True)
        return d, "Read"
    return ROOT, ""


def command(cid, claude_sid, first, mcp_cfg, tools=""):
    cmd = [CLAUDE, "-p", "--output-format", "stream-json", "--verbose", "--tools", tools,
           "--mcp-config", mcp_cfg, "--strict-mcp-config", "--allowedTools", "mcp__wa",
           "--append-system-prompt", SYSTEM.replace("Kavin", OWNER)]
    return cmd + (["--session-id", claude_sid] if first else ["--resume", claude_sid])


def _run(cid, text, popen=subprocess.Popen):
    chat = db.get_doc("chat", cid)[0]
    first = not any(m["role"] == "bot" for m in chat["messages"])
    started = now()
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump({"mcpServers": {"wa": {"command": sys.executable, "args": ["-m", "app.botmcp"], "cwd": str(ROOT),
                                         "env": {"WA_BOT_SID": cid, "WA_DB": str(db.DB), "PYTHONPATH": str(ROOT)}}}}, f)
        cfg = f.name
    reply, error, p, timer = "", "", None, None
    try:
        cwd, tools = workdir(chat)
        p = popen(command(cid, chat["claude_session"], first, cfg, tools), cwd=str(cwd), stdin=subprocess.PIPE,
                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        RUNS[cid]["proc"] = p
        if RUNS[cid].get("stopped"):  # Stop pressed before Claude started
            p.kill()
        timer = threading.Timer(TIMEOUT, p.kill)
        timer.start()
        p.stdin.write(text)
        p.stdin.close()
        for line in p.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            RUNS[cid]["steps"] += _step(ev)
            if ev.get("type") == "result":
                reply = ev.get("result") or ""
                if ev.get("is_error"):
                    error = reply or ev.get("subtype", "error")
        p.wait()
        timer.cancel()
        if p.returncode and not reply:
            error = (p.stderr.read() or f"claude exited with {p.returncode}").strip()[-500:]
    except OSError as e:
        error = f"could not start Claude CLI: {e}"
    except Exception as e:  # never leave the chat stuck "running": end it with the error and stop Claude
        error = f"bot stopped: {type(e).__name__}: {e}"
        if p is not None:
            p.kill()
        if timer is not None:
            timer.cancel()
    finally:
        os.unlink(cfg)
    acts = [a["id"] for a in db.get_all("action").values() if a["sid"] == cid and a["at"] >= started]
    stopped = RUNS[cid].get("stopped") and not reply
    with db.tx():
        chat = db.get_doc("chat", cid)[0]
        chat["messages"].append({"role": "bot", "text": "Stopped." if stopped else reply if not error else f"Bot error: {error}",
                                 "at": now(), "steps": RUNS[cid]["steps"], "actions": acts, "error": bool(error) and not stopped,
                                 **({"stopped": True} if stopped else {})})
        chat["updated"] = now()
        db.put_doc("chat", cid, chat)
    RUNS.pop(cid, None)


def stop(cid):
    """Stop the answer being written for this chat (the page sends this on Esc). ValueError if nothing is running."""
    with LOCK:
        run = RUNS.get(cid)
        if not run:
            raise ValueError("the bot is not answering this chat")
        run["stopped"] = True
        if run.get("proc"):
            run["proc"].kill()


def send(cid, text, popen=subprocess.Popen, wait=False, files=()):
    """Add the owner's message (and attached files, already saved under data/uploads/bot) and start Claude on it.
    Returns the chat id. ValueError if busy or empty."""
    text = (text or "").strip()
    files = [f for f in files if f.get("file", "").startswith("bot/")]
    if not text and not files:
        raise ValueError("empty message")
    prompt = text or "Look at the attached file(s)."
    if files:
        prompt += "\n\nAttached files (open them with the Read tool):\n" + "\n".join(
            f"- {uploads.path_of(f['file'])}  ({f['name']}, {f['type']})" for f in files)
    with LOCK:
        if cid and cid in RUNS:
            raise ValueError("the bot is still answering this chat")
        chat = db.get_doc("chat", cid)[0] if cid else None
        if not chat:
            cid = uuid.uuid4().hex[:12]
            chat = {"id": cid, "title": (text or files[0]["name"])[:60], "created": now(), "updated": now(),
                    "claude_session": str(uuid.uuid4()), "messages": [], "cwd": "uploads"}
        if files and chat.get("cwd") != "uploads":
            raise ValueError("attach files in a new chat (this chat started before attachments existed)")
        chat["messages"].append({"role": "user", "text": text, "at": now(), "files": files})
        chat["updated"] = now()
        db.put_doc("chat", cid, chat)
        RUNS[cid] = {"steps": [], "started": time.time()}
    t = threading.Thread(target=_run, args=(cid, prompt, popen), daemon=True)
    t.start()
    if wait:
        t.join()
    return cid


def target(a):
    """What an action changes: two pending actions with the same target are versions of one change."""
    x = a["args"]
    if a["type"] == "add_draft":
        return ("draft", x.get("tab"), (x.get("body") or "").strip()[:80])
    if a["type"] in ("set_close_msg", "set_due", "mark_done", "edit_loop"):
        return ("loop", x.get("id"), a["type"] if a["type"] != "edit_loop" else ",".join(sorted(x.get("fields", {}))))
    if a["type"] in ("move_jira", "edit_jira"):
        return (a["type"], x.get("key"))
    if a["type"] == "attach_jira":
        return ("attach", x.get("key"), ",".join(f["name"] for f in x.get("files", [])))
    if a["type"] == "comment_jira":
        return ("comment", x.get("key"), x.get("kind"))
    if a["type"] == "create_jira":
        return ("newjira", (x.get("summary") or "").strip().lower()[:60])
    if a["type"] == "update_project":
        return ("project", x.get("name"))
    if a["type"] == "add_note":
        return ("note", (x.get("title") or "").strip().lower()[:60])
    if a["type"] == "edit_note":
        return ("note", x.get("id"))
    if a["type"] == "git":
        return ("git", x.get("project"), "\n".join(x.get("steps", [])))
    if a["type"] == "add_reminder":
        return ("reminder", (x.get("text") or "").strip()[:60])
    return (a["type"], a["id"])


def supersede(applied):
    """Mark older pending versions of the same change as replaced (same chat, same target)."""
    t = target(applied)
    for o in db.get_all("action").values():
        same_draft = applied["type"] == "add_draft" and o["type"] == "add_draft" and \
            (o["args"].get("title") == applied["args"].get("title") or target(o) == t)
        if o["status"] == "pending" and o["id"] != applied["id"] and o["sid"] == applied["sid"] and \
                (same_draft or (o["type"] == applied["type"] and target(o) == t) or
                 (t[0] == "loop" and target(o)[:2] == t[:2] and o["type"] == "set_close_msg" and applied["type"] == "set_close_msg")):
            o.update(status="superseded", decided=now(), by=applied["id"])
            db.put_doc("action", o["id"], o)


def apply_action(aid, decision):
    """decision 'apply' runs the queued change; 'discard' drops it. Each action is used once."""
    refresh = False
    with db.tx():
        a = db.get_doc("action", aid)[0]
        if not a:
            raise ValueError("no such change")
        if a["status"] != "pending":
            raise ValueError(f"already {a['status']}" + (f": created {a['result']['key']}" if a.get("result", {}).get("key") else ""))
        if decision == "apply":
            x = a["args"]
            if a["type"] == "add_draft":
                drafts.add_section(drafts.FILES[x["tab"]][1], x["title"], x["body"])
            elif a["type"] in ("set_close_msg", "set_due", "mark_done", "edit_loop"):
                data = loops.load()
                if a["type"] == "edit_loop":
                    loops.edit_owner(data, x["id"], x["fields"])
                elif a["type"] == "set_close_msg":
                    loops.edit_owner(data, x["id"], {"close_msg": x["text"]})
                elif a["type"] == "set_due":
                    loops.edit_owner(data, x["id"], {"due": x["due"]})
                else:
                    loops.done(data, x["id"], datetime.now().astimezone())
                loops.save(data)
            elif a["type"] == "move_jira":
                from app import sources
                sources.jira_move(x["key"], x["to"])  # the one write that leaves work asst: owner pressed Apply
                refresh = True
            elif a["type"] == "create_jira":
                from app import sources
                key = sources.jira_create(x["project"], x["summary"], x["description"], x["due"], x["assignee_id"],
                                          x.get("labels") or [], x.get("parent"))
                a["result"] = {"key": key}
                if x.get("status"):
                    try:
                        sources.jira_move(key, x["status"])
                        a["result"]["moved_to"] = x["status"]
                    except ValueError as e:  # created; only the move failed: say so on the card
                        a["result"]["move_error"] = str(e)
                refresh = True
            elif a["type"] in ("edit_jira", "comment_jira"):
                from app import sources
                if a["type"] == "edit_jira":
                    sources.jira_edit(x["key"], x.get("summary"), x.get("add_labels") or [])
                else:
                    sources.jira_comment(x["key"], x["text"])
                refresh = True
            elif a["type"] == "attach_jira":
                from app import sources
                _, files = sources.repo_files(x["project"], [f["path"] for f in x["files"]], commit=x["commit"])
                # shortcut: if file 3 of 5 fails, 1-2 are already on Jira and Apply again re-sends them; fine for a handful of files
                a["result"] = {"attached": [r for (p, d), f in zip(files, x["files"])
                                            for r in sources.jira_attach(x["key"], f["name"], d, mimetypes.guess_type(p)[0] or "application/octet-stream")]}
                refresh = True
            elif a["type"] == "git":
                from app import sources
                # result.ok false = stopped at a failing step; the steps before it (a push, a PR) have already happened
                a["result"] = sources.git_run(x["project"], x["steps"], x.get("base", ""))
            elif a["type"] in ("add_note", "edit_note"):
                a["result"] = {"note": notes.save(x["text"], x.get("id", ""), x["title"])["id"]}
            elif a["type"] == "add_reminder":
                reminders.add(x["text"], x["at"], x.get("repeat", "none"))
            elif a["type"] == "update_project":
                projects.save_one(x["name"], x["fields"], "claude")
            else:
                raise ValueError(f"unknown action {a['type']}")
        elif decision != "discard":
            raise ValueError("decision must be apply or discard")
        a.update(status="applied" if decision == "apply" else "discarded", decided=now())
        db.put_doc("action", aid, a)
        if decision == "apply":
            supersede(a)
    if refresh:  # after the write lock is released: the refresh writes the tasks itself and must not wait on us
        subprocess.run([sys.executable, "-m", "app.jira"], cwd=str(ROOT), capture_output=True, timeout=60,
                       env={**os.environ, "WA_DB": str(db.DB)})
    return a
