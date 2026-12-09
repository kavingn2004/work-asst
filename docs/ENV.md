# work asst: environment variables

work asst needs only three settings, all for Jira. Everything else has a working default.

## 1. Required: `.env`

Copy `.env.example` to `.env` in the project folder and fill it in:

```
JIRA_SITE=https://stacx24team.atlassian.net
JIRA_EMAIL=<your Jira login email>
# API token: https://id.atlassian.com/manage-profile/security/api-tokens
JIRA_TOKEN=<your own token>
```

| Variable | What it is |
| --- | --- |
| `JIRA_SITE` | Your Jira site address |
| `JIRA_EMAIL` | The email you log in to Jira with |
| `JIRA_TOKEN` | Your personal Jira API token (make one at the link above) |

Each person uses their own email and token. `.env` is git-ignored and must never be shared or committed.

You can also set these from the page: Jira tasks > **Add Jira key** (or **Change Jira key**).

## 2. Optional settings

Leave them unset to use the default.

| Variable | Default | What it changes |
| --- | --- | --- |
| `WA_PORT` | `8765` | Port the page runs on (http://127.0.0.1:8765) |
| `WA_DB` | `data/work.db` | The database file |
| `WA_UPLOADS` | `data/uploads` | Where attached files are saved |
| `WA_WEB` | `web/dist` | The built web page |
| `WA_ENV` | `.env` | Which env file holds the Jira login |
| `WA_CLAUDE` | `claude` on PATH, else `~/.local/bin/claude` | The Claude CLI that WA Bot runs |
| `WA_CDP` | `http://127.0.0.1:9222` | Debug Chrome used by the Open buttons |
| `WA_NO_DRIVE` | unset | Any value turns off copying loop proof files to Google Drive (tests set it) |

`WA_BOT_SID` is set by work asst itself while WA Bot runs. Do not set it.

## 3. Example: run on another port

```
WA_PORT=8800 .venv/bin/python -m app.server
```
