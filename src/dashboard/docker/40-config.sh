#!/bin/sh
# Runs when the container starts: turns environment variables into /config.json (read by the dashboard at start-up).
# Only the variables that are set end up in the file; anything unset keeps the value built into the app.
set -e
OUT=/usr/share/nginx/html/config.json
esc() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
add() { # add KEY VALUE (string)
  [ -n "$2" ] || return 0
  [ -n "$BODY" ] && BODY="$BODY,"
  BODY="$BODY\"$1\":\"$(esc "$2")\""
}
BODY=""
add apiUrl "$DASHBOARD_API_URL"
add apiToken "$DASHBOARD_API_TOKEN"
add snapshotUrl "$DASHBOARD_SNAPSHOT_URL"
add errorEndpoint "$DASHBOARD_ERROR_ENDPOINT"
if [ "$DASHBOARD_SHOW_DEMO" = "true" ]; then [ -n "$BODY" ] && BODY="$BODY,"; BODY="$BODY\"showDemo\":true"; fi
# DASHBOARD_CAMERAS is a JSON array: [{"id":"entrance","name":"Entrance","nameAr":"المدخل","stream":"http://..."}]
if [ -n "$DASHBOARD_CAMERAS" ]; then [ -n "$BODY" ] && BODY="$BODY,"; BODY="$BODY\"cameras\":$DASHBOARD_CAMERAS"; fi
printf '{%s}\n' "$BODY" > "$OUT"
echo "[dashboard] wrote $OUT"
