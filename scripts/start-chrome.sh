#!/bin/sh
# Login autostart: the debug-port Chrome (profile ~/.config/chrome-work-asst) with the three working tabs.
# Waits up to 60 s for the work asst page so its tab does not open on an error page right after boot.
for i in $(seq 1 60); do
    curl -s -o /dev/null http://127.0.0.1:8765/ && break
    sleep 1
done
exec /opt/google/chrome/chrome \
    --remote-debugging-port=9222 --remote-debugging-address=127.0.0.1 \
    --user-data-dir="$HOME/.config/chrome-work-asst" --no-first-run \
    https://dashboard.bhanetwork.org/open-loops \
    https://app.slack.com/client/T0A9A0BEK0B \
    "http://127.0.0.1:8765/loops?s=all"
