# work asst

A local page on http://127.0.0.1:8765 with four tabs:

- **BHA drafts, Jira drafts, Stacx drafts**: the draft files `~/projects/bha/draft.txt`,
  `~/projects/bha/jira_draft.txt` and `~/projects/stacx/draft.txt`, edited in place (Copy, Edit, Clear,
  Clear all, Undo/Redo, generated time). Same behaviour as `~/projects/bha/draft_ui.py`.
- **Loops**: `data/loops.json`, filled by a read-only pull of the BHA dashboard through your logged-in Chrome.

Nothing is sent to Slack, Jira or the dashboard from here. Local git only: no remote.

## Run

```
python3 -m app.server                      # http://127.0.0.1:8765
WA_PORT=8799 python3 -m app.server         # another port
.venv/bin/python -m app.pull               # one pull now (needs Chrome, below)
python3 -m app.pull --dry-run --from-samples data/pull_sample   # show what a pull would change; saves nothing
```

Environment overrides: `WA_PORT`, `WA_BHA_DRAFT`, `WA_JIRA_DRAFT`, `WA_STACX_DRAFT`, `WA_LOOPS` (loops.json),
`WA_TIMES` (generated-times file, default `data/draft_times.json`). When `WA_TIMES` is not set, the first start
copies `~/projects/bha/.draft_times.json` to `data/draft_times.json` if that file does not exist yet.

Set up once: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt` (only `websocket-client`).

## Tests

```
python3 -m pytest -q
```

No network, no Chrome: the pull tests use a fake fetcher and a fake websocket module.

## Chrome for the pull

The pull reads two dashboard routes (`/api/open-loops`, `/api/bays/decision-watches`) with `fetch` inside an
open, logged-in dashboard tab. GET only; it never posts, clicks or navigates. Start Chrome with:

```
google-chrome --remote-debugging-port=9222 --remote-debugging-address=127.0.0.1
```

then open https://dashboard.bhanetwork.org and log in. Desktop launcher line (in a copy of
`google-chrome.desktop` under `~/.local/share/applications/`):

```
Exec=/usr/bin/google-chrome --remote-debugging-port=9222 --remote-debugging-address=127.0.0.1 %U
```

**Security note:** while Chrome runs with the debug port open, any program on this laptop can control that
Chrome, including your logged-in sessions. The port is bound to 127.0.0.1 only, and it is open only when you
start Chrome this way.

If Chrome is not running, no dashboard tab is open, or you are logged out, the pull keeps the old data and the
Loops tab shows "Last pull failed: <reason>".

`data/pull_sample/` holds one response per route for the tests. Right now they are **synthetic** (built from the
dashboard's TypeScript types); replace them with real captures before enabling the timer.

## Agent guide to `data/loops.json`

Read it as a file, or `GET http://127.0.0.1:8765/api/loops.json` (read-only, the file's bytes).

```
{"meta": {"version": 1, "last_pull": {"at": ISO time, "ok": bool, "reason": "", "loops": n, "watches": m} | null},
 "items": {"<id>": {...item...}}}
```

- **id**: `LOOP-<13 digits>-<4>` (dashboard loop), `DW-<13 digits>-<4>` (decision watch), `AT-<airtable id>`
  (a dashboard loop with no loop id), `MAN-<yyyymmddHHMMSS>` (added on the page, or a migrated card with no id).
  The short id on the page is the last 4 characters of a LOOP/DW id.
- **kind**: `loop` or `watch`.
- **source**:
  - `dashboard`: created by a pull;
  - `migrated`: from `~/projects/bha/followups.txt` (2026-12-04);
  - `manual`: added with "Add loop" on the page.
- **Pulled fields** (a pull overwrites them): `title`, `status`, `raised`, `link`, `watch`, `last_pulled`, and
  `about` while `about_edited` is false.
- **Owner fields** (a pull never touches them): `due` (YYYY-MM-DD or null), `urgent`, `how_to_close`,
  `close_msg`, and `about` once edited (`about_edited: true`; every migrated item has it).
- **Closed**: `closed`, `closed_at`, and `closed_by: "owner"` when closed with Done on the page.
- **Open or closed, one rule**: a status is open if it is one of `open`, `in progress`, `watching`, `escalating`
  (any case); anything else (`closed`, `answered`, `moved`, `escalated`, `cancelled`, unknown) is closed.
  - A pulled item with a closed status is closed, whatever its source.
  - An id missing from a pull is closed only if its source is `dashboard`. Migrated and manual items are never
    closed by absence (the pull only sees your own loops and watches).
  - A pulled item that is open again is reopened, unless you closed it with Done.
  - Manual items are never touched by a pull.
- **State** (computed, not stored): closed → Closed; no due → Urgent if `urgent`, else Later; due before today →
  Overdue; due today → Today; due tomorrow or `urgent` → Urgent; else Later.

Known v1 duplicate: a follow-up card that named both a `LOOP-` and a `DW-` id became one item (keyed by the id
whose last 4 characters match the card's code). When the pull brings the other id, it shows up as a second card,
so expect a few duplicates.

## Install and switch (for the owner to run; the builder ran none of this)

`work-asst` replaces `bha-drafts` on the same port, so stop the old one first.

1. `systemctl --user stop bha-drafts`
2. `cp systemd/work-asst.service systemd/work-asst-pull.service systemd/work-asst-pull.timer ~/.config/systemd/user/`
3. `systemctl --user daemon-reload && systemctl --user enable --now work-asst`
4. Only after the real dashboard samples are in `data/pull_sample/` and the tests pass:
   `systemctl --user enable --now work-asst-pull.timer`
5. Rollback: `systemctl --user disable --now work-asst work-asst-pull.timer && systemctl --user start bha-drafts`

`~/projects/bha/draft_ui.py` stays as the backup for a week. (After the switch you may also want
`systemctl --user disable bha-drafts` so it does not take the port at the next login.)
