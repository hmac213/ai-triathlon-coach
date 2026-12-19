#!/usr/bin/env bash
# Runs every check: format, lint, types, tests, offline evals, web types.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_env.sh"

cd "$ROOT/backend"
uv sync --quiet
uv run ruff format --check .
uv run ruff check .
uv run mypy coach
uv run pytest -q
PYTHONPATH=. uv run python ../evals/run.py --llm offline

cd "$ROOT/web"
[ -d node_modules ] || npm install --silent
npm run typecheck
