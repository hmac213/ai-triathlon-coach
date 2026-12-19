#!/usr/bin/env bash
# Runs the evals. Offline by default (free); pass "anthropic" to run them
# against the real model, which costs money.
#
#   scripts/evals.sh
#   scripts/evals.sh anthropic
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_env.sh"

cd "$ROOT/backend"
uv sync --quiet
PYTHONPATH=. uv run python ../evals/run.py --llm "${1:-offline}"
