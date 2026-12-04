# work asst: design

**Date:** 2026-12-04
**Status:** approved by the owner in chat, 2026-12-04

## Goal

Turn the local drafts page (`~/projects/bha/draft_ui.py`, service `bha-drafts`, 127.0.0.1:8765) into its own project, **work asst**, and make the Loops & watches tab fill itself: the owner's open loops and decision watches are pulled from the BHA dashboard through his own logged-in Chrome. All data is kept in files a chat agent can read later.

## Decisions (and why)

| # | Decision | Why |
|---|---|---|
| D1 | Project in `~/projects/personal/work-asst`, local git, no GitHub remote | It holds Slack/loop data; stays on this laptop |
| D2 | Drafts stay in their current `.txt` files: `~/projects/bha/draft.txt`, `~/projects/bha/jira_draft.txt`, `~/projects/stacx/draft.txt` | CLAUDE.md rules, memory notes and check-in routines write there; moving them breaks all writers |
| D3 | Loops and watches stored in one JSON file, `data/loops.json`, keyed by id | Merged on every pull without touching the owner's notes; readable by a person and by a chat agent |
| D4 | Pull through Chrome's local debug port (CDP), read-only, on a 15-minute timer | Uses the owner's existing dashboard login; no password stored anywhere |
| D5 | On-request sync by Claude (Slack + dashboard in Chrome) stays as a manual process, no code | Covers details the API does not give (drafted close messages, thread context) |
| D6 | One new dependency, `websocket-client`, in the project's own venv | CDP needs a WebSocket client; the standard library has none |

Rejected: storing the dashboard password in `.env` (owner chose the Chrome route); a Slack bot/user token (not needed for v1); keeping loops in `followups.txt` (free text breaks on automatic merge); SQLite (not needed until history or thousands of rows are wanted).

## 1. Layout

```
work-asst/
  app/server.py      HTTP page on 127.0.0.1:8765 (same address as today)
  app/drafts.py      parse / edit / clear the draft .txt sections (from draft_ui.py)
  app/loops.py       loops.json load/save, merge, state (overdue/today/urgent/later/closed)
  app/pull.py        Chrome (CDP) pull, run by the timer or by hand
  data/loops.json    loops + watches (git-tracked; the agent reads it)
  data/pull_sample/  one saved real response per route, for tests
  tests/             unit tests, no live calls
  systemd/           work-asst.service, work-asst-pull.service, work-asst-pull.timer
  README.md          run, install, Chrome start command, agent guide to the fields
```

`work-asst.service` replaces `bha-drafts.service` (same port). The old `draft_ui.py` stays in `~/projects/bha` as a backup until the new page has run for a week.

## 2. Chrome pull

1. The owner starts Chrome once with `--remote-debugging-port=9222` (bound to 127.0.0.1). The README gives the exact command and a desktop launcher line.
2. `pull.py` reads `http://127.0.0.1:9222/json`, picks an open tab on `dashboard.bhanetwork.org` (it does not open or navigate tabs).
3. Over that tab's WebSocket it runs `Runtime.evaluate` with `fetch(url, {credentials: 'include'})` for:
   - `/api/open-loops` (the owner's table, Kavin)
   - `/api/bays/decision-watches` (watches on the owner)
   GET only. It never POSTs, PATCHes or clicks.
4. Responses are normalised into records (section 3) and merged into `loops.json`.
5. Failure (no Chrome, no dashboard tab, 401 not logged in, non-JSON, timeout 20 s): the old data is kept; `loops.json` `meta.last_pull` records `{at, ok: false, reason}` and the page shows it.

The exact response shapes and query parameters are unknown today. **First build step:** read one real response of each route from the owner's Chrome, save it to `data/pull_sample/`, and write the normaliser against it.

## 3. Data: `data/loops.json`

```json
{
  "meta": {"version": 1, "last_pull": {"at": "2026-12-04T10:00:00+05:30", "ok": true, "reason": "", "loops": 43, "watches": 19}},
  "items": {
    "LOOP-1788044070645-018M": {
      "id": "LOOP-1788044070645-018M", "kind": "loop", "source": "dashboard",
      "title": "...", "status": "In Progress", "raised": "2026-08-20", "link": "https://...",
      "watch": "DW-1793621770574-1G7A",
      "due": "2026-12-08", "urgent": false,
      "about": "...", "how_to_close": "...", "close_msg": "",
      "closed": false, "closed_at": null, "first_seen": "...", "last_pulled": "..."
    }
  }
}
```

- `kind`: `loop` or `watch`. `source`: `dashboard` or `manual`.
- **Pulled fields** (overwritten on every pull): `title`, `status`, `raised`, `link`, `watch`, `last_pulled`, and `about` only while the owner has not edited it.
- **Owner fields** (never overwritten by a pull): `due`, `urgent`, `how_to_close`, `close_msg`, and `about` once edited (`about_edited: true`).
- New id from a pull: added with empty owner fields. Id gone from the pull or status Closed: `closed: true`, `closed_at` set; hidden unless the Closed filter is on. Manual items are never closed by a pull.
- Writes are atomic (temp file + rename). The file is saved with sorted keys and 2-space indent so git diffs stay readable.

## 4. Page

- Tabs: BHA drafts, Jira drafts, Stacx drafts (unchanged behaviour: Copy, Edit, Clear, Undo/Redo, generated time) and Loops & watches.
- Loops & watches card: state pill, title, id, due (or "No due date"), About loop, How to close, Close msg with Copy close msg. Filters: All, Overdue, Today, Urgent, Later, Closed.
- State rules: closed → Closed; no due → Later (Urgent if `urgent`); due < today → Overdue; due = today → Today; due = tomorrow or `urgent` → Urgent; else Later.
- Edit changes owner fields only. Done sets `closed: true` (kept in the file, not deleted). Add creates a `manual` item.
- A line at the top: "Last pull: 10:00, ok, 43 loops, 19 watches" or "Last pull failed: not logged in".
- `GET /api/loops.json`: read-only, the whole file, for the chat agent.

## 5. Migration

The 32 cards in `~/projects/bha/followups.txt` move into `loops.json`: the id is taken from the title or the About text (`LOOP-…` or `DW-…`; the short code alone, e.g. `FWSU`, when the full id is not in the text), with due, urgent, About, How to close and Close msg kept. Cards with no id become `manual` items. `followups.txt` is kept as a backup and no longer read.

## 6. Testing

- drafts: section parsing (both header styles), edit and clear keep the other sections.
- loops: state rules (each state, edge days), merge keeps owner fields, closes items gone from a pull, never closes manual items, atomic save.
- pull: normaliser against the saved samples; failure paths (no Chrome, no tab, 401, bad JSON) leave the data untouched and record the reason. No live network in tests.
- server: one smoke test that each tab renders and `/api/loops.json` returns the file.

## Risks

- While Chrome runs with the debug port open, any local program can control Chrome. The port is bound to 127.0.0.1 and only opened when the owner starts Chrome that way.
- The dashboard API may change shape; the normaliser fails closed (keeps old data, shows the reason).

## Not in v1

Today/routine view, Slack reading, writing back to the dashboard, a chat agent itself.
