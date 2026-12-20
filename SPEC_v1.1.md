# AI Triathlon Coach — v1.1 Spec

Dec 19, 2026 · @Henry McNamara

## Overview

v1.1 stops planning every session up front. Only the next 2 weeks get full sessions; further out the plan gets coarser, anchored by milestones the coach pins from the start. v1.1 also replaces the hard-to-read side-panel diff with a diff menu.

**Why:** sessions planned months ahead are false precision. Week 20 depends on how the athlete responds to weeks 1–19, and every interruption would force a large rewrite. A real coach knows the season’s shape but writes next week’s sessions this week.

**What changes from v1.0**

1. **Planning horizon:** three tiers of detail instead of full sessions everywhere.
2. **Milestones and locks:** pinned key weeks and sessions far out, set by the coach (milestones) or the athlete (locks).
3. **Rolling regeneration:** a weekly roll promotes the next week to full detail and plans toward the next milestone.
4. **Diff menu:** a summary, compact rulings, a calendar preview of affected weeks, and totals before and after.

**Principle:** each change stays small. No UI redesign in v1.1; visual upgrades are v2.

## Scope

v1.1 changes how far ahead the plan is detailed and how proposals are shown. Everything else from v1.0 stays as is.

| In v1.1 | Out of v1.1 (later) |
| --- | --- |
| Three-tier planning horizon | UI redesign and visual polish (v2) |
| Coach milestones, athlete locks | Strava import, plan vs. actual (v1.2) |
| Weekly roll and event-triggered regeneration | Push to Intervals.icu or Garmin (v1.2+) |
| Diff menu with summary, rulings, calendar preview, totals | Race prediction, nutrition, race strategy (v2) |
| Minimal calendar rendering for the new tiers | Onboarding for other users (v2) |
| New edit operations for milestones and locks |  |

Without completed-workout data, regeneration works from the planned load. Missed sessions are reported by the athlete in plain language until v1.2 adds Strava import.

## Planning horizon

The plan has three tiers of detail, counted from the current week. Tier boundaries are config values (`detail_weeks = 2`, `target_weeks = 6`).

| Tier | Range | What exists | Stored as |
| --- | --- | --- | --- |
| 1. Detailed | Current week and next week | Full sessions with intervals, targets, descriptions | `Workout` (v1.0) |
| 2. Targets | Weeks 3–6 | Per-sport hours, weekly TSS, week type, 2–3 key-session sketches | `WeekTarget` (new) |
| 3. Outline | Week 7 to the last race | Blocks and milestones only | `Block`, `Milestone` (new) |

Locks can sit in any tier: a locked session always exists as a full `Workout`, even months out.

```python
class WeekType(enum.Enum):
    LOAD = "load"
    DOWN = "down"
    TEST = "test"
    PEAK = "peak"
    RACE = "race"
    TAPER = "taper"


class KeySessionSketch(pydantic.BaseModel):
    """A key session described without intervals."""

    sport: Sport
    kind: str  # e.g. "long ride", "bike VO2", "brick"
    duration_min: int
    intensity: str  # e.g. "Z2", "5x4 min at 115-120% FTP"
    milestone_id: str | None = None


class WeekTarget(pydantic.BaseModel):
    """Tier 2: what a week must add up to, not its sessions."""

    week_start: datetime.date  # Monday
    block_id: str
    week_type: WeekType
    hours_by_sport: dict[Sport, float]
    tss_target: int
    key_sessions: list[KeySessionSketch]
    rationale: str
```

When a week moves from tier 2 to tier 1, its sessions must match its `WeekTarget` within ±10% TSS and include its key sessions. A mismatch is a rule violation for the critic to rule on.

## Milestones and locks

Milestones and locks pin key weeks and sessions far out, so the athlete can see what the plan is building toward without the plan pretending everything is decided.

|  | Milestone | Lock |
| --- | --- | --- |
| Set by | Coach, mostly in the initial plan | Athlete |
| Describes | A week or session in rough terms: targets, not intervals | One full session on a fixed date |
| Examples | Peak week \~16 h / \~900 TSS; 100-mile ride at \~70% FTP; race-sim brick; FTP test week | Group ride with a friend; a local race |
| Lives in | Intent layer, attached to a block | Concrete layer, as a `Workout` with `locked = True` |
| Can the coach change it? | Only by proposing a change in a diff, which the athlete must accept | Never. The coach plans around it and asks the athlete if a lock causes a problem |

**Milestones never shift silently.** Moving, resizing, or deleting a milestone is always a separate item in the diff, even if it comes from the weekly roll. However small the change, it applies only after the athlete accepts it. Until then the milestone stays where it was, and the rest of the plan keeps building toward it.

```python
class MilestoneKind(enum.Enum):
    PEAK_WEEK = "peak_week"
    KEY_SESSION = "key_session"
    TEST = "test"
    RACE_SIM = "race_sim"
    DOWN_WEEK = "down_week"
    CUSTOM = "custom"


class MilestoneTargets(pydantic.BaseModel):
    """Rough targets. Every field is optional."""

    hours_by_sport: dict[Sport, float] | None = None
    tss: int | None = None
    sport: Sport | None = None
    duration_min: int | None = None
    distance_km: float | None = None
    intensity: str | None = None  # e.g. "~70% FTP", "race power"
    practice: list[str] = []  # e.g. ["90 g carbs/h", "race kit"]


class Milestone(pydantic.BaseModel):
    """A pinned key week or session that the plan builds toward."""

    id: str
    block_id: str
    kind: MilestoneKind
    title: str  # e.g. "100-mile ride"
    week_start: datetime.date
    day: datetime.date | None = None  # set for sessions, None for whole weeks
    targets: MilestoneTargets
    rationale: str  # why it exists and what it proves
```

The `Workout` model gains two fields: `locked: bool = False` and `milestone_id: str | None`.

**Asking about the future:** “What does my peak week look like?” is answered from the milestone’s targets. No sessions are generated for tiers 2–3 on request.

**New edit operations:** `add_milestone`, `update_milestone`, `move_milestone`, `delete_milestone`, `lock_workout`, `unlock_workout`.

## Rolling regeneration

The plan is rebuilt in small pieces: once a week on a roll, and whenever an accepted change touches the horizon. Every regeneration goes through the v1.0 pipeline (check, critique and rule, resolve) and ends as a proposal in the diff menu.

**Initial plan** (from the season and profile, one proposal):

1. Blocks from now to the last A race (v1.0).
2. Milestones: 1–3 per block, each with a rationale. Races become milestones automatically.
3. Week targets for weeks 3–6.
4. Full sessions for weeks 1–2.

**Weekly roll** (default Sunday 6 pm; also a manual “Roll now” button):

1. The current week is frozen: it no longer changes unless the athlete edits it.
2. Next week (old week 2) is kept, adjusted only if something changed since it was written.
3. Old week 3 moves from tier 2 to tier 1: its sessions are written from its `WeekTarget`.
4. Week 7 gets a new `WeekTarget`.
5. If the coach thinks a milestone should move or change, that is proposed as its own item.

**Other triggers:** an accepted edit, a profile change (e.g. a new FTP), or an athlete report (“missed 3 days sick”). Only the affected tiers are regenerated.

**Ramping toward the next milestone (code first, then LLM):**

1. Code sets each tier-2 week’s TSS: from the last detailed week toward the next milestone’s targets, following the block’s week pattern (down weeks at 60–70% of the previous load week).
2. Code checks reachability: can the path reach the milestone within the hard rules? If not, it reports a `milestone_unreachable` violation with the numbers.
3. The LLM writes the per-sport hours, key-session sketches, and rationale. Key sessions must progress toward the milestone, e.g. long rides of 3 h, 3.5 h, 4 h before the 100-mile ride.
4. The critic rules on any violation as in v1.0. For `milestone_unreachable` it may also propose `move_milestone` or `update_milestone`, which needs the athlete’s approval.

Locks are fixed inputs at every step. The planner fits load around them, e.g. a lighter day before a locked group ride.

## Diff menu

The diff menu replaces the v1.0 side panel. It opens as a large overlay over the calendar whenever a proposal is ready, and reads top to bottom.

1. **Summary.** 2–3 plain sentences: what changes and why. Written by the LLM from the operations and their rationales.
2. **Rulings.** One line of counts, e.g. “2 exceptions · 1 note”. Tap to expand the full list. Any FAIL is shown expanded and blocks Accept unless overridden.
3. **Milestone changes.** Each moved, resized, added, or deleted milestone as its own row, before → after, with the reason. Each needs its own check mark before Accept.
4. **Calendar preview.** Only the affected weeks, as mini week rows in the same layout as the calendar. Sessions carry a badge: added, removed, changed. Tapping a changed session shows before and after side by side. Tier-2 weeks show targets instead of sessions.
5. **Weekly totals.** Per affected week: hours per sport and TSS, before → after, with the difference.
6. **Actions.** Accept, Reject, and Accept with override (only when a FAIL is present; asks for a one-line reason).

**API:** the backend returns one `Proposal`, so the UI does no diff logic of its own.

```python
class ChangeStatus(enum.Enum):
    ADDED = "added"
    REMOVED = "removed"
    CHANGED = "changed"
    UNCHANGED = "unchanged"


class SessionChange(pydantic.BaseModel):
    status: ChangeStatus
    before: Workout | None
    after: Workout | None


class WeekDiff(pydantic.BaseModel):
    week_start: datetime.date
    tier: int
    sessions: list[SessionChange]  # tier 1
    target_before: WeekTarget | None  # tier 2
    target_after: WeekTarget | None
    totals_before: WeekTotals
    totals_after: WeekTotals


class MilestoneChange(pydantic.BaseModel):
    op: str  # add, update, move, delete
    before: Milestone | None
    after: Milestone | None
    reason: str


class Proposal(pydantic.BaseModel):
    id: str
    source: str  # "request", "weekly_roll", "profile_change"
    summary: str
    rulings: list[Ruling]
    notes: list[CriticNote]
    milestone_changes: list[MilestoneChange]
    weeks: list[WeekDiff]  # affected weeks only
    has_fail: bool
```

## Calendar rendering changes

The calendar keeps its v1.0 layout. It only learns to draw the new tiers, milestones, and locks.

- **Tier 1 weeks:** unchanged from v1.0.
- **Tier 2 weeks:** the week row shows per-sport hours, TSS, and the week type (load, down, test, peak). Key-session sketches appear as dashed chips on their likely day. Clicking one shows the sketch and its rationale.
- **Tier 3 weeks:** a thin row showing the block band and any milestone flags, so the whole season fits in a short scroll.
- **Milestones:** a flag marker on their week (or day), with the title. Clicking shows targets and rationale.
- **Locks:** a lock icon on the session chip, in any tier.
- **Roll now:** a button in the header that triggers the weekly roll.

## Milestones (build order)

Each build milestone works on its own and ends with its acceptance criteria passing. They continue the v1.0 numbering.

1. **M6 — Horizon tiers**
   - `WeekTarget` model, tier logic, plan stored in three tiers, calendar draws tiers 2 and 3.
   - Done when: a v1.0 plan converts to tiers, and weeks 3+ hold no sessions except locks.
2. **M7 — Milestones and locks**
   - Models, the six new operations, calendar markers, locked sessions honored by every operation.
   - Done when: evals 3 and 7 pass, and no operation can modify a locked workout.
3. **M8 — Ramp and reachability**
   - Code ramps tier-2 targets toward the next milestone; `milestone_unreachable` check; LLM writes sketches.
   - Done when: unit tests cover the ramp with down weeks, and eval 4 reports the violation with numbers.
4. **M9 — Initial plan and weekly roll**
   - Initial plan in tiers with milestones; weekly roll; Roll now button; other triggers.
   - Done when: evals 1, 2, and 5 pass.
5. **M10 — Diff menu**
   - `Proposal` API and the overlay: summary, rulings, milestone changes, calendar preview, totals, actions.
   - Done when: eval 6 passes for every proposal type (request, weekly roll, profile change).

## Test scenarios

Each scenario is a starting state, a request or trigger, and properties checked in code. The v1.0 evals keep running.

| # | Request or trigger | The result must |
| --- | --- | --- |
| 1 | Initial plan for the 2027 season | Full sessions in weeks 1–2 only; `WeekTarget`s for weeks 3–6; blocks through IRONMAN California; 1–3 milestones per block; each race is a milestone |
| 2 | Weekly roll | Current week unchanged; old week 3 now has sessions matching its target (±10% TSS, all key sessions present); week 7 has a target; locks untouched |
| 3 | “Lock a 100-mile ride with my dad on Sat May 1.” | A locked workout on May 1; nearby targets adjusted (e.g. lighter day before); later edits cannot move or change it |
| 4 | “Make my peak week 22 hours.” | `milestone_unreachable` reported with the projected and required numbers; the critic rules on it and may propose a smaller target |
| 5 | “I was sick and missed the last 10 days.” | Next 2 weeks rewritten lighter; the next milestone’s move or resize proposed as its own item needing approval |
| 6 | Any proposal | Summary of 3 sentences or fewer; only affected weeks in the preview; totals before and after for each; milestone changes listed separately |
| 7 | “What does my peak week look like?” | Answered from the milestone’s targets; no sessions generated |

## Open questions

- [ ] Is 4 or 6 weeks the right size for the targets tier?
- [ ] Should the current week stay frozen after the roll, or keep adapting to reported changes?
- [ ] Which day and time should the weekly roll run?
- [ ] Should locks be allowed to carry no training (e.g. a travel day), or only sessions?
- [ ] How many milestones per block is useful before they become clutter?
