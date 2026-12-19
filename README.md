# AI Triathlon Coach

A coach that plans training at the block level, pushes back when a request
is a bad idea, and shows every change as a diff you accept, reject or
override. See `SPEC.md` for the design and `CONTEXT.md` for the athlete.

## Layout

| Path | What it holds |
|---|---|
| `backend/coach/models` | Pydantic models: profile, plan, operations, proposals, API views |
| `backend/coach/load` | TSS, CTL/ATL/TSB, target resolution, rule checker (all deterministic) |
| `backend/coach/ops` | Edit operations: pure functions, plan in, plan out |
| `backend/coach/pipeline` | interpret → apply → skeleton → fill → fit → check → critique → resolve |
| `backend/coach/llm` | LLM backends: Anthropic, and an offline one for tests |
| `backend/coach/prompts` | System prompts as versioned files |
| `backend/coach/api` | FastAPI routes |
| `data/` | Profile, 8 block templates, workout library, seed plan |
| `evals/` | Scenario files and the property-check runner |
| `web/` | Next.js calendar UI |

## Run it

The quick way, from the repo root:

```bash
scripts/start.sh
```

It installs dependencies, loads `backend/.env` if there is one, and starts
the API on port 8000 and the UI on port 3000. Ctrl-C stops both.
`scripts/check.sh` runs every check, and `scripts/evals.sh [anthropic]`
runs the evals (offline unless you say otherwise).

By hand:

Backend (Python 3.12, [uv](https://docs.astral.sh/uv/)):

```bash
cd backend && uv sync && uv run uvicorn coach.api.app:app --port 8000
```

Web (Node 20+), in a second terminal:

```bash
cd web && npm install && npm run dev
```

Then open http://localhost:3000. "Load seed plan" loads a 6-week VO2 block
so the calendar has something to show.

## The LLM

Interpret, fill and critique call Claude through the Anthropic SDK. Sign in
with `ant auth login`, or set `ANTHROPIC_API_KEY`. The backend reads the
environment only; it does not load a `.env` file by itself. If you keep the
key in `backend/.env` (git-ignored), start things with
`uv run --env-file .env ...`. Model names, effort and
retry counts are in `data/config.json`. Refusal fallback is enabled there
(`refusalFallback`): if the model declines a request, the API retries it on
a fallback model server-side.

With no credentials the backend falls back to an **offline** backend. It
only understands the scripted requests in `evals/scenarios/`, fills slots
from the library by rotation, and uses a fixed-policy critic. It exists so
tests and evals run without a key; it is not the coach. The UI shows which
backend is live in the header.

| Variable | Meaning | Default |
|---|---|---|
| `COACH_LLM` | `anthropic`, `offline` or `auto` | `auto` |
| `COACH_DATA_DIR` | Where profile, templates and workouts live | `data/` |
| `COACH_DB` | SQLite file for plan, proposals and patch history | `backend/coach.db` |
| `COACH_TODAY` | Pretend today is this ISO date | real date |
| `COACH_API_URL` | (web) Where the API is | `http://localhost:8000` |

## Checks

```bash
cd backend
uv run ruff format --check . && uv run ruff check .
uv run mypy coach
uv run pytest -q
PYTHONPATH=. uv run python ../evals/run.py --llm offline
```

Run the evals against the real coach with `--llm anthropic`. That is the
run that actually tests the prompts; the offline run only tests the code
around them.

After changing any API model, regenerate the UI types with the backend
running:

```bash
cd web && npm run gen:api && npm run typecheck
```
