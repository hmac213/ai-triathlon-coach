#!/usr/bin/env bash
# Starts the API and the web UI together. Ctrl-C stops both.
#
#   scripts/start.sh            # API on :8000, UI on :3000
#   API_PORT=8001 WEB_PORT=3001 scripts/start.sh
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_env.sh"

need uv "Install it from https://docs.astral.sh/uv/"
need npm "Install Node 20 or newer."

API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-3000}"
export COACH_API_URL="http://localhost:$API_PORT"

if [ -n "${ANTHROPIC_API_KEY:-}${ANTHROPIC_AUTH_TOKEN:-}" ]; then
  echo "LLM: anthropic (credentials found)"
else
  echo "LLM: offline (no ANTHROPIC_API_KEY; only scripted eval requests work)"
fi

echo "Installing dependencies..."
(cd "$ROOT/backend" && uv sync --quiet)
if [ ! -d "$ROOT/web/node_modules" ]; then
  (cd "$ROOT/web" && npm install --silent)
fi

pids=()
cleanup() {
  trap - INT TERM EXIT
  for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done
  wait 2>/dev/null || true
}
trap cleanup INT TERM EXIT

(cd "$ROOT/backend" && exec uv run uvicorn coach.api.app:app --port "$API_PORT") &
pids+=($!)
(cd "$ROOT/web" && exec npx next dev -p "$WEB_PORT") &
pids+=($!)

echo
echo "API: http://localhost:$API_PORT    UI: http://localhost:$WEB_PORT"
echo "Ctrl-C to stop both."
# Exit as soon as either one dies, which stops the other. (A polling loop
# rather than `wait -n`, which macOS's bash 3.2 does not have.)
while true; do
  for pid in "${pids[@]}"; do
    kill -0 "$pid" 2>/dev/null || exit 1
  done
  sleep 1
done
