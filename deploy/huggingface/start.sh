#!/usr/bin/env bash
# Start the API on 127.0.0.1:8000 (reachable only inside the container) and the frontend on 0.0.0.0:7860 (the Space's
# app_port). The frontend fetches from the API on the server side. If either process exits, stop the other and exit,
# so the Space restarts instead of serving half an app.
set -uo pipefail

APP="${EVENTWEFT_ROOT:-/home/user/app}"
export EVENTWEFT_API_URL="http://127.0.0.1:8000"
mkdir -p "${EVENTWEFT_RUNTIME_DIR:-/tmp/eventweft-runtime}"

uvicorn eventweft.api.app:app --host 127.0.0.1 --port 8000 &
api=$!

stop() {
  kill "$api" ${web:+"$web"} 2>/dev/null
  wait 2>/dev/null
}
trap 'stop; exit 143' TERM INT

# Wait for the API to accept connections before the frontend takes traffic (at most 60 s).
for _ in $(seq 1 120); do
  if ! kill -0 "$api" 2>/dev/null; then
    echo "start.sh: the API exited during startup" >&2
    wait "$api"
    exit 1
  fi
  (exec 3<>/dev/tcp/127.0.0.1/8000) 2>/dev/null && break
  sleep 0.5
done

node "$APP/frontend/node_modules/next/dist/bin/next" start "$APP/frontend" --hostname 0.0.0.0 --port 7860 &
web=$!

wait -n "$api" "$web"
status=$?
if kill -0 "$api" 2>/dev/null; then dead="frontend"; else dead="API"; fi
echo "start.sh: the $dead exited with status $status; stopping" >&2
stop
exit $(( status == 0 ? 1 : status ))
