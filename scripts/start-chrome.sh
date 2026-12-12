#!/bin/sh
# Login autostart: the debug-port Chrome (profile ~/.config/chrome-work-asst) with the three working tabs.
# Addresses come from .env (see .env.example). Waits up to 60 s for the work asst page so its tab does not open on an error page.
ENV="${WA_ENV:-$(dirname "$0")/../.env}"
val() { v=$(grep -E "^$1=" "$ENV" 2>/dev/null | tail -1 | cut -d= -f2- | tr -d "\"'"); echo "${v:-$2}"; }
CDP=$(val WA_CDP http://127.0.0.1:9222)
PORT=$(val WA_PORT 8765)
for i in $(seq 1 60); do
    curl -s -o /dev/null "http://127.0.0.1:$PORT/" && break
    sleep 1
done
exec /opt/google/chrome/chrome \
    --remote-debugging-port="${CDP##*:}" --remote-debugging-address=127.0.0.1 \
    --user-data-dir="$HOME/.config/chrome-work-asst" --no-first-run \
    "$(val WA_DASHBOARD https://dashboard.bhanetwork.org)/open-loops" \
    "$(val WA_SLACK_WORKSPACE https://bayshorizonnetwork.slack.com)" \
    "http://127.0.0.1:$PORT/loops?s=all"
