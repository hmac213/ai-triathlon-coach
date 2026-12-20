# Conventions for Claude Code

`SPEC.md` is the source of truth for what this project does, with
`SPEC_v1.1.md` layered on top (planning tiers, milestones, locks, weekly
roll, diff menu). `CONTEXT.md`
describes the athlete. `README.md` says how to run things.

## Rules

- The load model is deterministic Python. The LLM never computes TSS. Code
  detects rule violations; the critic rules on them.
- All coaching logic lives in `backend/coach`. The UI only renders API
  responses and sends requests; it holds no training logic.
- Follow the Google Python Style Guide: type annotations on every function,
  Google-style docstrings (Args, Returns, Raises), 80-column lines, import
  modules rather than individual names, no mutable default arguments.
- The coach never changes a locked workout, and never changes a milestone
  without its own diff item. Tier-2 TSS targets come from code; the LLM
  only writes hours, sketches and rationale.
- Operations are pure functions with pytest unit tests.
- Every LLM call returns JSON validated by a Pydantic model. Prompts live in
  `backend/coach/prompts`, not inline.
- After any API model change, regenerate `web/src/api/schema.ts`
  (`npm run gen:api` in `web/`). Never edit it by hand.
- Build one milestone at a time. Each ends with its acceptance criteria
  passing.
- Henry's real plan lives on Intervals.icu. Never write to it.
- No secrets in code, config or data files. API credentials come from the
  environment.

## Checks to run before finishing a change

From `backend/`:

```bash
uv run ruff format --check . && uv run ruff check .
uv run mypy coach
uv run pytest -q
PYTHONPATH=. uv run python ../evals/run.py --llm offline
```

From `web/` (after `npm run gen:api` if API models changed):

```bash
npm run typecheck
```
