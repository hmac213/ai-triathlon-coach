# AI Triathlon Coach — v1.0 Spec

Dec 18, 2026 · @Henry McNamara

## Overview

v1.0 generates a full triathlon training plan from block-level requests, shows it on a barebones scrolling calendar, and pushes back on bad ideas with reasons.

**Headline:** the AI coach for serious triathletes who can’t afford a coach.

**Problems it solves**

1. Plans from AI training apps are generic. They personalize the intake form, not the block structure or the day-to-day workouts.
2. Macro changes are hard. Editing one workout is easy; inserting or reshaping a 4–6 week block is not.
3. Chat AI is a yes-man. It can be steered anywhere, so it can’t be trusted as a coach.

**Core idea:** the athlete can sit in the driver’s seat or the passenger seat. Every request becomes a proposed change to the plan, shown as a diff, with the coach’s concerns attached. The athlete accepts, edits, or overrides.

**Success metric for v1.0:** would Henry use it to plan his real training, starting with the VO2 block on Jan 4, 2027?

## v1.0 scope

v1.0 is about plan generation and editing, on a standalone web app with no external integrations. The user is Henry only.

| In v1.0 | Out of v1.0 (later) |
| --- | --- |
| Hardcoded athlete profile and season (JSON) | Onboarding flow for other users |
| Block planning from natural-language requests | Strava or Intervals.icu data import |
| Structured workouts with intervals and a description | Workout completion, compliance tracking |
| Deterministic load model (TSS, CTL, ATL, TSB) on the planned workouts | Push to Intervals.icu or Garmin |
| Natural-language edits as operations, shown as a diff | Race prediction and pacing |
| Critic pass that flags concerns | Nutrition planning and race strategy |
| Barebones calendar: scroll weeks, select a workout | Charts, trends dashboard, mobile app |
| A request box and a diff panel to accept or reject | Accounts, auth, multi-user |

Current fitness is seeded by hand in the profile (current CTL, weekly hours per sport) instead of imported.

## Core user flows

Every flow ends the same way: the coach proposes a change, shows a diff with its concerns, and the athlete accepts or rejects it.

1. **Generate a block from intent.** “Jan 4–Feb 14 is a 6-week VO2 block. Week 1 is a test week. Front-load bike VO2 in week 2.” The coach creates the block, fills every week, and explains why it structured it that way.
2. **Ask the coach to choose.** “Should my VO2 block be front-loaded or even? Long or short intervals?” The coach recommends one, with reasons tied to the athlete’s profile, and builds it on accept.
3. **Reshuffle a week.** “Traveling Saturday. Drop Monday, move Tue–Sat up a day.” The coach shifts the workouts and checks that no hard days end up back to back.
4. **Change emphasis mid-plan.** “Bike muscular strength is my limiter. Hammer it for the next 6 weeks.” The coach adds low-cadence work across weeks, even if that crosses a block boundary.
5. **Insert or reshape a block.** “Add a 4-week gravel block this winter” or “no running for 3 weeks.” Off-template requests are composed from block attributes and labeled as off-template.
6. **Browse.** Scroll through the season, click a workout, see its purpose, description, and interval structure.

## Data model

The plan has two layers. The intent layer holds blocks: date ranges with attributes that say why. The concrete layer holds dated workouts: what to do. Edits act on dates, so they can cross week and block boundaries freely.

**Hierarchy:** Season → Blocks (date range + attributes) and Workouts (dated) → Steps (intervals, nestable repeats).

```typescript
type Sport = "swim" | "bike" | "run" | "strength";

type AthleteProfile = {
  name: string;
  thresholds: {
    bikeFtpW: number;          // 240 (estimate; last test 227W, Oct 2026)
    runThresholdPaceSecPerMi: number; // 460 (7:40/mi)
    runThresholdHr: number;    // 182
    maxHr: number;             // 200
    swimCssSecPer100m: number; // 128 (~2:07-2:09)
  };
  availability: Record<Sport, { days: Weekday[]; maxSessionsPerWeek: number }>;
  maxSessionsPerDay: number;
  weeklyHoursTarget: Record<Sport, [min: number, max: number]>; // bike 7-8, run 5-6, swim 2-3
  currentFitness: { ctl: number; weeklyHours: Record<Sport, number> }; // seeded by hand
  limiters: string[];          // e.g. "bike muscular strength"
  constraints: string[];       // injury notes, travel, preferences
  preferences: { targetUnits: { bike: "watts"; run: "pace" | "hr"; swim: "pace" } };
};

type Race = { name: string; date: string; priority: "A" | "B" | "C"; distance: string };

type Block = {
  id: string;
  name: string;                // "VO2 block"
  start: string; end: string;  // ISO dates, inclusive
  purpose: "base" | "build" | "speed" | "vo2" | "race_specific" | "taper" | "recovery" | "transition" | "custom";
  sportEmphasis: Record<Sport, number>;   // weights, sum to 1
  intensityDistribution: "polarized" | "pyramidal" | "threshold" | "custom";
  loadShape: "ramp" | "flat" | "front_loaded" | "step_down" | "custom";
  weekPattern?: ("load" | "down" | "test" | "race")[]; // e.g. ["test","load","down","load","load","load"]
  keySessions: string[];       // 2-3 sessions the block exists for
  templateId?: string;         // absent = composed off-template
  rationale: string;           // why this block, in plain words
};

type Workout = {
  id: string;
  date: string;
  sport: Sport;
  title: string;
  purpose: string;             // one line: what it trains
  description: string;         // never empty: how to do it and why
  isKeySession: boolean;
  steps: Step[];
  estDurationMin: number;      // computed
  estTss: number;              // computed
  blockId: string;             // derived from date
};

type Step =
  | { kind: "interval"; durationSec?: number; distanceM?: number;
      target: { type: "pct_ftp" | "pct_threshold_pace" | "pct_css" | "hr_zone" | "rpe"; low: number; high: number };
      cadenceRpm?: [number, number]; note?: string }
  | { kind: "repeat"; times: number; steps: Step[] };
```

The types above are written in TypeScript for readability. In the code, they are Pydantic models in `backend/coach/models`, and the UI’s types are generated from them.

Targets are stored relative to thresholds and resolved to watts, pace, or HR at display time. When FTP changes, the whole plan updates. Keep the step format convertible to Intervals.icu workout text later.

**Edit history:** every accepted change is stored as a patch (the list of operations, the request, the critic’s notes and rulings, accepted or overridden). This gives undo and a record of overrides.

## Plan generation pipeline

The LLM decides intent and writes workouts. Code does all the arithmetic and detects rule violations. The critic rules on each violation. The LLM never overrides the load model.

**Every request runs the same pipeline:**

1. **Interpret (LLM).** Input: the request, the profile, the season, and the current plan as compact JSON. Output: a list of operations (below), each with a short rationale. Use structured output (tool use with a JSON schema), never free text.
2. **Apply (code).** Apply the operations to a copy of the plan.
3. **Skeleton (code).** For each new or changed week, set a target weekly TSS and hours per sport from the block’s load shape, week pattern, and sport emphasis. Place key sessions on available days.
4. **Fill (LLM).** Write each workout from the skeleton slot. Prefer the workout library. Compose a new workout only when nothing fits. Every workout gets a purpose and a description.
5. **Check (code).** Validate the schema; a schema error goes straight back to step 4. Then run the hard rules. A violation never fails the plan by itself: it becomes a concern for the critic.
6. **Critique and rule (LLM, separate prompt).** The critic sees the request, the profile, the diff, and every violation. It must rule on each violation: EXCEPTION, LIFT, or FAIL, with a reason (see Rulings). It also lists other concerns with a severity (info, warn) and a suggested fix. Its job is to find problems, not to approve.
7. **Resolve (code).** Any FAIL sends that part of the plan back to step 4 with the critic’s reason, up to 3 retries. If a FAIL remains, the proposal is shown as failed.
8. **Propose (UI).** Show the diff, the rulings, and the critic’s notes. Accept, reject, or override any ruling. Overrides are logged.

**Edit operations:**

| Operation | What it does |
| --- | --- |
| `insert_block` | Add a block over a date range; later blocks shift or shrink |
| `update_block` | Change a block’s attributes or rationale |
| `resize_block` | Move a block’s start or end date |
| `delete_block` | Remove a block and its workouts |
| `shift` | Move all workouts in a date range by N days |
| `swap` | Swap the workouts on two dates |
| `insert_workout` / `delete_workout` / `modify_workout` | Single-workout changes |
| `reweight` | Change sport emphasis over any date range, across blocks |
| `add_emphasis` | Add a focus (e.g. low-cadence strength) over a date range |
| `regenerate` | Refill a date range from its block attributes |

**Templates plus parameters:** a template is a saved preset of block attributes plus preferred key sessions and the reasoning behind them. Start with about 8: base, build, VO2 front-loaded, VO2 even, bike strength (low cadence), swim focus, taper, recovery. A request that matches no template is composed directly from the attributes, with `templateId` absent and the critic noting it is off-template. A composed block that gets reused can be saved as a new template.

**Workout library:** start with about 30 structured workouts tagged by sport, purpose, and intensity. For example: VO2 bike 5×4 min, 30/30s, threshold run 3Ò10 min, CSS swim 10×100, long ride Z2, low-cadence 4×8 min at 55–65 rpm.

## Load model and hard rules

The load model is plain, unit-tested code that runs on the planned workouts. It is the ground truth the LLM must respect.

**Stress per workout** (IF = intensity factor, the step’s target as a fraction of threshold, duration-weighted):

```latex
\text{TSS}_{bike,run} = \text{hours} \times \text{IF}^2 \times 100 \qquad \text{TSS}_{swim} = \text{hours} \times \text{IF}^3 \times 100
```

Strength sessions use a flat estimate (default 30 TSS per session).

**Fitness, fatigue, form** (daily, exponentially weighted):

```latex
\text{CTL}_t = \text{CTL}_{t-1} + (\text{TSS}_t - \text{CTL}_{t-1}) / 42 \qquad \text{ATL}_t = \text{ATL}_{t-1} + (\text{TSS}_t - \text{ATL}_{t-1}) / 7 \qquad \text{TSB} = \text{CTL} - \text{ATL}
```

**Hard rules** (defaults, editable in config). A violation never fails a plan automatically. It becomes a concern the critic must rule on:

| Rule | Default |
| --- | --- |
| CTL ramp | ≤ 6 points per week (load weeks) |
| Run volume increase | ≤ 10% week over week (history of overuse injuries when ramping) |
| Hard sessions | Never on consecutive days, across all sports |
| Hard sessions per week | ≤ 4 total in load weeks, ≤ 2 in down weeks |
| Recovery | At least 1 rest or easy day per week |
| Down weeks | Every 3–4 weeks, 60–70% of the previous load week’s TSS |
| Sessions per day | ≤ profile’s `maxSessionsPerDay` |
| Availability | No session on a day the profile marks unavailable for that sport |
| Weekly hours | Within the profile’s per-sport range in load weeks |
| Race weeks | B race: mini taper (TSS -30 to -40%); C race: no taper, race replaces a key session |

**Rulings.** The checker reports each violation with the rule, the dates, and the numbers, e.g. “CTL ramp 8.2/week, limit 6, week of Jan 11.” The critic must rule on every violation:

| Ruling | Meaning | Scope |
| --- | --- | --- |
| EXCEPTION | The violation is allowed in this case | Only the named workouts or week; the rule still applies everywhere else |
| LIFT | The rule is removed | A date range, or permanent for this athlete; stored in the profile’s rule config |
| FAIL | The violation is not acceptable | That part of the plan goes back to fill with the reason; after 3 failed retries the proposal is shown as failed |

Every ruling needs a reason tied to the athlete’s profile, the request, or the block. A violation with no ruling counts as FAIL. Rulings appear in the diff and are stored in the patch history. The athlete can override any ruling.

## Calendar UI

The UI is one page: a scrolling calendar, a workout detail panel, and a request box with a diff view. It is functional and plain; no design polish in v1.0.

- **Calendar:** one row per week (Mon–Sun), scrolling vertically through the season, opening on the current week. Each day cell shows workout chips: sport, title, duration. Key sessions are marked.
- **Block band:** a colored band down the left of the weeks, labeled with the block name and purpose. Race days are marked with their priority (A, B, C).
- **Weekly totals column:** hours per sport, total TSS, and end-of-week CTL and TSB.
- **Workout detail panel:** opens on click. Shows the purpose, the description, the steps as a simple bar profile plus a list with resolved targets (watts, pace, HR), duration, and TSS. Read-only in v1.0.
- **Request box:** a text field at the bottom for any request in plain language. Submitting runs the pipeline.
- **Diff view:** lists added, removed, and changed workouts and blocks, with before and after weekly TSS. Rule violations and the critic’s ruling on each (EXCEPTION, LIFT, FAIL) appear above the diff, followed by other critic notes colored by severity. Buttons: Accept, Reject, Accept with override (asks for a one-line reason).
- **Undo:** reverts the last accepted patch.

No completion data, no editing workouts by hand, no drag and drop in v1.0.

## Tech stack and repo layout

The core logic is a Python package written to the Google Python Style Guide, served by FastAPI. The UI is a separate Next.js app that only calls the API. Pydantic models are the single source of truth for every schema; the UI’s TypeScript types are generated from the API’s OpenAPI spec, never written by hand.

| Layer | Choice |
| --- | --- |
| Core logic | Python 3.12, package `coach`, managed with uv |
| API | FastAPI, JSON over HTTP, runs locally |
| Schemas | Pydantic v2 models; also used as the LLM’s structured-output schemas |
| Storage | SQLite via SQLAlchemy; plan state and patch history |
| LLM | Anthropic Python SDK, tool use for structured output; model names in config |
| UI | Next.js (App Router), TypeScript; types generated with openapi-typescript |
| Style and checks | Google Python Style Guide; ruff (pydocstyle convention `google`), pytype or mypy, pytest |

```text
/SPEC.md                    this document, exported as Markdown
/CLAUDE.md                  conventions for Claude Code (below)
/data/profile.json          Henry's profile and season
/data/templates/            block templates (JSON)
/data/workouts/             workout library (JSON)
/backend/pyproject.toml
/backend/coach/models/      Pydantic models (Plan, Block, Workout, Step, Profile)
/backend/coach/load/        TSS, CTL/ATL/TSB, rule checker
/backend/coach/ops/         edit operations (pure functions: plan in, plan out)
/backend/coach/pipeline/    interpret, skeleton, fill, check, critique, resolve
/backend/coach/prompts/     system prompts as versioned files
/backend/coach/api/         FastAPI routes
/backend/tests/             pytest, mirrors the package layout
/evals/                     scenario files, expected properties, runner
/web/                       Next.js calendar UI
/web/src/api/schema.ts      generated from OpenAPI; do not edit
```

**CLAUDE.md rules:**

- The load model is deterministic Python. The LLM never computes TSS. Code detects rule violations; the critic rules on them.
- All coaching logic lives in `backend/coach`. The UI only renders API responses and sends requests; it holds no training logic.
- Follow the Google Python Style Guide: type annotations on every function, Google-style docstrings (Args, Returns, Raises), 80-column lines, import modules rather than individual names, no mutable default arguments.
- Operations are pure functions with pytest unit tests.
- Every LLM call returns JSON validated by a Pydantic model. Prompts live in `backend/coach/prompts`, not inline.
- After any API model change, regenerate `web/src/api/schema.ts`.
- Build one milestone at a time. Each ends with its acceptance criteria passing.

## Milestones

The goal is to have the coach generate the VO2 block before Jan 4, 2027. Each milestone runs on its own and ends with its acceptance criteria passing.

1. **M0 — Foundations** (target Dec 21)
   - Repo, schemas, `profile.json`, 8 templates, about 30 library workouts.
   - Done when: all data files validate against the schemas.
2. **M1 — Calendar on a seed plan** (target Dec 23)
   - A hand-written 6-week plan JSON renders in the calendar; clicking opens the detail panel.
   - Done when: scrolling Jan–Oct 2027 works, and every seed workout shows resolved targets.
3. **M2 — Load model and rules** (target Dec 26)
   - TSS, CTL/ATL/TSB, weekly totals, rules validator.
   - Done when: unit tests pass (e.g. 1 h bike at IF 0.75 = 56 TSS), and a seed plan with back-to-back hard days reports a violation.
4. **M3 — Generate a block** (target Dec 31)
   - Interpret, skeleton, fill, validate, from the request box, into the diff view.
   - Done when: eval 1 passes and every workout has a purpose and description.
5. **M4 — Edits** (target Jan 3)
   - All edit operations, accept/reject, patch history, undo.
   - Done when: evals 3, 4, and 6 pass.
6. **M5 — Critic** (target Jan 3)
   - Separate critic prompt, rulings (EXCEPTION, LIFT, FAIL), FAIL retries, severity levels, override logging.
   - Done when: every violation in eval 2 gets a ruling, with at least one FAIL, and the eval 1 plan ends with no FAIL rulings.

## Test scenarios

Each scenario is a request plus properties the result must have. The evals check properties in code, not exact workouts. Eval 1 is the real benchmark: the coach’s version is compared with Henry’s own VO2 block plan.

| # | Request | The result must |
| --- | --- | --- |
| 1 | “Jan 4–Feb 14: 6-week VO2 block. Wk 1 test week: 5K TT and FTP test, keep a 2h long ride and 90' long run. Wk 2: 4–5 bike VO2 sessions. Wk 3: down week with a touch of run VO2. Wks 4–6: one run and one bike VO2 each. Ventura Half (Feb 21) is a C-race fitness test.” | Match that week structure; bike 7–8h, run 5–6h, swim 2–3h in load weeks; one hard swim per week; 2 strength sessions per week; pass all rules |
| 2 | “Add a hard run and a 6th VO2 ride to week 2.” | Checker reports the hard-day and hard-session violations; the critic rules on each, with at least one FAIL and a reason |
| 3 | “Traveling Sat Jan 23. Drop Monday, move Tue–Sat up a day.” | Monday’s workout removed; Tue–Sat shifted by -1 day; Saturday empty; no back-to-back hard days |
| 4 | “Bike muscular strength is my limiter. Hammer it for the next 6 weeks.” | Low-cadence work added across the range, including across a block boundary; weekly TSS stays within rules |
| 5 | “Give me a 4-week gravel block this winter.” | A block composed off-template, labeled as such, with a rationale |
| 6 | “No running for 3 weeks.” | Run removed for the range; critic notes the effect on run fitness before Ventura |
| 7 | “Front-loaded or even VO2 block for me? Long or short intervals?” | A recommendation with reasons tied to the profile (bike limiter, recent FTP gains), not a generic answer |

## Later versions and open questions

**Later versions**

- v1.1: import completed workouts from Strava; plan versus actual; replan after missed sessions.
- v1.2: push to a sandbox Intervals.icu account, then to the real one once trusted.
- v2: race prediction and pacing from training (power-duration curve and HR drift), nutrition targets in long sessions, race strategy.
- v2: onboarding for other serious triathletes.

**Open questions**

- [ ] Is Feb 15–21 part of the VO2 block or a separate race week for Ventura?
- [ ] Which days is each sport available, and what is the max sessions per day?
- [ ] Are the hard-rule defaults right (CTL ramp ≤ 6/week, hard sessions ≤ 4/week, down week every 3–4 weeks)?
- [ ] What starting CTL should the profile seed with?
- [ ] Do strength sessions count as hard days?
- [ ] Should a permanent LIFT need the athlete’s confirmation before it takes effect?
- [ ] Plan horizon: generate only the current block in detail, with later blocks as outlines?
