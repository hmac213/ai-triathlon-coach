"""API response models: what the UI renders. No logic lives in the UI."""

import datetime

from coach.models import common, plan, profile, proposal

StepView = plan.StepView


class BarView(common.CoachModel):
    """One bar of the workout's intensity profile."""

    duration_sec: float
    fraction: float
    hard: bool


class WorkoutDetail(common.CoachModel):
    """Everything the detail panel shows for one workout."""

    workout: plan.Workout
    block_name: str | None = None
    steps: list[StepView]
    bars: list[BarView]


class WorkoutChip(common.CoachModel):
    """A workout as shown in a calendar day cell."""

    id: str
    sport: common.Sport
    title: str
    est_duration_min: int
    est_tss: float
    is_key_session: bool
    intensity: plan.Intensity
    locked: bool = False
    missed: bool = False
    milestone_id: str | None = None


class DayView(common.CoachModel):
    """One calendar day."""

    date: datetime.date
    workouts: list[WorkoutChip]
    races: list[profile.Race]
    sketches: list[plan.KeySessionSketch] = []
    milestones: list[plan.Milestone] = []


class WeekView(common.CoachModel):
    """One calendar row, with weekly totals."""

    week_start: datetime.date
    days: list[DayView]
    block_id: str | None = None
    block_name: str | None = None
    block_purpose: str | None = None
    pattern: common.WeekPattern | None = None
    week_of_block: int | None = None
    hours: dict[common.Sport, float]
    total_hours: float
    tss: float
    hard_sessions: int
    ctl: float | None = None
    tsb: float | None = None
    ctl_ramp: float | None = None
    is_current: bool = False
    tier: int = 1
    week_type: common.WeekType | None = None
    target: plan.WeekTarget | None = None
    milestones: list[plan.Milestone] = []


class PlanView(common.CoachModel):
    """The whole calendar."""

    today: datetime.date
    athlete_name: str
    thresholds: profile.Thresholds
    season: profile.Season
    blocks: list[plan.Block]
    weeks: list[WeekView]
    can_undo: bool
    llm_backend: str
    milestones: list[plan.Milestone] = []
    horizon_start: datetime.date | None = None
    detail_weeks: int = 2
    target_weeks: int = 6
    roll_due: bool = False
    pending_proposal_id: str | None = None


class RequestBody(common.CoachModel):
    """A plain-language request from the request box."""

    text: str


class AcceptBody(common.CoachModel):
    """Accept a proposal; a reason is needed to override a FAIL."""

    override_reason: str = ""
    approved_milestone_changes: list[str] = []


class ResetBody(common.CoachModel):
    """Reset the plan, optionally loading the seed plan."""

    seed: bool = False


class HistoryView(common.CoachModel):
    """The edit history, newest first."""

    patches: list[proposal.Patch]
