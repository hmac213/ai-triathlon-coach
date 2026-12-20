"""Edit operations: the only way a request changes the plan."""

import datetime
from typing import Annotated, Literal

import pydantic

from coach.models import common, plan, profile


class _Op(common.CoachModel):
    """Fields shared by every operation."""

    rationale: str = pydantic.Field(
        description="One or two sentences: why this operation."
    )


class BlockDraft(common.CoachModel):
    """Block attributes. Absent ones come from the template or defaults."""

    name: str
    start: datetime.date
    end: datetime.date
    purpose: plan.BlockPurpose
    template_id: str | None = pydantic.Field(
        default=None,
        description="Template to start from. Omit for off-template.",
    )
    sport_emphasis: dict[common.Sport, float] | None = pydantic.Field(
        default=None,
        description=(
            "Weights summing to 1. Omit to keep the athlete's normal "
            "balance from their weekly hour targets."
        ),
    )
    intensity_distribution: plan.IntensityDistribution | None = None
    load_shape: plan.LoadShape | None = None
    week_pattern: list[common.WeekPattern] | None = None
    key_sessions: list[str] | None = None
    key_session_specs: list[common.KeySessionSpec] | None = pydantic.Field(
        default=None,
        description="Default key sessions for a load week.",
    )
    week_key_sessions: list[list[common.KeySessionSpec]] | None = (
        pydantic.Field(
            default=None,
            description=(
                "Key sessions per week, one list per block week. Use it "
                "when the athlete specifies week-by-week structure."
            ),
        )
    )
    rationale: str


class BlockChanges(common.CoachModel):
    """Attribute changes for `update_block`. Absent means unchanged."""

    name: str | None = None
    purpose: plan.BlockPurpose | None = None
    sport_emphasis: dict[common.Sport, float] | None = None
    intensity_distribution: plan.IntensityDistribution | None = None
    load_shape: plan.LoadShape | None = None
    week_pattern: list[common.WeekPattern] | None = None
    key_sessions: list[str] | None = None
    key_session_specs: list[common.KeySessionSpec] | None = None
    week_key_sessions: list[list[common.KeySessionSpec]] | None = None
    rationale: str | None = None


class InsertBlock(_Op):
    """Add a block over a date range; later blocks shift or shrink."""

    op: Literal["insert_block"] = "insert_block"
    block: BlockDraft
    overlap: Literal["shrink", "shift"] = "shrink"


class UpdateBlock(_Op):
    """Change a block's attributes or rationale."""

    op: Literal["update_block"] = "update_block"
    block_id: str
    changes: BlockChanges
    regenerate: bool = pydantic.Field(
        default=True,
        description="Refill the block's workouts from the new attributes.",
    )


class ResizeBlock(_Op):
    """Move a block's start or end date."""

    op: Literal["resize_block"] = "resize_block"
    block_id: str
    start: datetime.date | None = None
    end: datetime.date | None = None


class DeleteBlock(_Op):
    """Remove a block and its workouts."""

    op: Literal["delete_block"] = "delete_block"
    block_id: str


class Shift(_Op):
    """Move all workouts in a date range by N days."""

    op: Literal["shift"] = "shift"
    start: datetime.date
    end: datetime.date
    days: int


class Swap(_Op):
    """Swap the workouts on two dates."""

    op: Literal["swap"] = "swap"
    date_a: datetime.date
    date_b: datetime.date


class InsertWorkout(_Op):
    """Add one workout. Give steps, a library id, or just a kind."""

    op: Literal["insert_workout"] = "insert_workout"
    date: datetime.date
    sport: common.Sport
    kind: str = pydantic.Field(
        default="endurance", description="Library kind, e.g. vo2."
    )
    library_id: str | None = None
    duration_min: int | None = pydantic.Field(default=None, ge=10, le=480)
    is_key_session: bool = False
    title: str | None = None
    purpose: str | None = None
    description: str | None = None
    steps: list[plan.Step] | None = None
    locked: bool = pydantic.Field(
        default=False,
        description=(
            "True when the athlete fixes this session on this date, "
            "e.g. a group ride or a local race. The coach then plans "
            "around it and never changes it."
        ),
    )


class DeleteWorkout(_Op):
    """Remove workouts by id, or everything on a date (and sport)."""

    op: Literal["delete_workout"] = "delete_workout"
    workout_ids: list[str] = []
    date: datetime.date | None = None
    sport: common.Sport | None = None


class ModifyWorkout(_Op):
    """Change one workout. Absent fields stay as they are."""

    op: Literal["modify_workout"] = "modify_workout"
    workout_id: str
    date: datetime.date | None = None
    library_id: str | None = None
    duration_min: int | None = pydantic.Field(default=None, ge=10, le=480)
    title: str | None = None
    purpose: str | None = None
    description: str | None = None
    steps: list[plan.Step] | None = None


class ReweightOp(_Op):
    """Change sport emphasis over any date range, across blocks."""

    op: Literal["reweight"] = "reweight"
    start: datetime.date
    end: datetime.date
    sport_emphasis: dict[common.Sport, float] = pydantic.Field(
        description=(
            "Only the sports to change. 0 removes the sport for the "
            "range. Other weights are relative to the block's emphasis."
        )
    )


class AddEmphasis(_Op):
    """Add a focus (e.g. low-cadence strength) over a date range."""

    op: Literal["add_emphasis"] = "add_emphasis"
    start: datetime.date
    end: datetime.date
    sport: common.Sport
    kind: str = pydantic.Field(
        description="Library kind to add, e.g. low_cadence."
    )
    focus: str
    sessions_per_week: int = pydantic.Field(default=1, ge=1, le=4)


class Regenerate(_Op):
    """Refill a date range from its block attributes."""

    op: Literal["regenerate"] = "regenerate"
    start: datetime.date
    end: datetime.date
    sports: list[common.Sport] | None = None


class MilestoneDraft(common.CoachModel):
    """A new milestone. Its block is the one covering its date."""

    kind: plan.MilestoneKind
    title: str
    week_start: datetime.date = pydantic.Field(
        description="Any date in the milestone's week."
    )
    day: datetime.date | None = pydantic.Field(
        default=None,
        description="Set for a single session; omit for a whole week.",
    )
    targets: plan.MilestoneTargets = plan.MilestoneTargets()
    rationale: str = pydantic.Field(
        description="Why it exists and what it proves."
    )


class AddMilestone(_Op):
    """Pin a key week or session that the plan builds toward."""

    op: Literal["add_milestone"] = "add_milestone"
    milestone: MilestoneDraft


class UpdateMilestone(_Op):
    """Change a milestone's targets or words. Absent means unchanged."""

    op: Literal["update_milestone"] = "update_milestone"
    milestone_id: str
    title: str | None = None
    kind: plan.MilestoneKind | None = None
    targets: plan.MilestoneTargets | None = pydantic.Field(
        default=None,
        description="Only the fields to change; the rest are kept.",
    )
    milestone_rationale: str | None = None


class MoveMilestone(_Op):
    """Move a milestone to another week (and day)."""

    op: Literal["move_milestone"] = "move_milestone"
    milestone_id: str
    week_start: datetime.date = pydantic.Field(
        description="Any date in the new week."
    )
    day: datetime.date | None = None


class DeleteMilestone(_Op):
    """Remove a milestone."""

    op: Literal["delete_milestone"] = "delete_milestone"
    milestone_id: str


class LockWorkout(_Op):
    """Lock an existing workout: fixed date and content from now on."""

    op: Literal["lock_workout"] = "lock_workout"
    workout_id: str


class UnlockWorkout(_Op):
    """Unlock a workout. Only when the athlete asks for it."""

    op: Literal["unlock_workout"] = "unlock_workout"
    workout_id: str


class ReportMissed(_Op):
    """Record training the athlete missed, and ease back afterwards."""

    op: Literal["report_missed"] = "report_missed"
    start: datetime.date
    end: datetime.date
    ease_back_weeks: int = pydantic.Field(
        default=2,
        ge=0,
        le=4,
        description="Weeks of reduced load after the missed range.",
    )
    ease_back_factor: float = pydantic.Field(
        default=0.7,
        gt=0.2,
        le=1.0,
        description=(
            "Load in the first week back as a share of normal; later "
            "weeks step back up to normal."
        ),
    )
    reason: str = ""


class SetThresholds(_Op):
    """Record new threshold values, e.g. after an FTP test."""

    op: Literal["set_thresholds"] = "set_thresholds"
    bike_ftp_w: float | None = pydantic.Field(default=None, gt=50, lt=600)
    run_threshold_pace_sec_per_mi: float | None = pydantic.Field(
        default=None, gt=200, lt=1200
    )
    run_threshold_hr: int | None = None
    max_hr: int | None = None
    swim_css_sec_per_100m: float | None = pydantic.Field(
        default=None, alias="swimCssSecPer100m", gt=50, lt=400
    )

    def merged(self, current: profile.Thresholds) -> profile.Thresholds:
        """Returns `current` with this operation's values applied."""
        changes = {
            name: getattr(self, name)
            for name in profile.Thresholds.model_fields
            if getattr(self, name) is not None
        }
        return current.model_copy(update=changes)


Operation = Annotated[
    InsertBlock
    | UpdateBlock
    | ResizeBlock
    | DeleteBlock
    | Shift
    | Swap
    | InsertWorkout
    | DeleteWorkout
    | ModifyWorkout
    | ReweightOp
    | AddEmphasis
    | Regenerate
    | AddMilestone
    | UpdateMilestone
    | MoveMilestone
    | DeleteMilestone
    | LockWorkout
    | UnlockWorkout
    | ReportMissed
    | SetThresholds,
    pydantic.Field(discriminator="op"),
]


class InterpretResult(common.CoachModel):
    """Structured output of the interpret step."""

    reply: str = pydantic.Field(
        description=(
            "The coach's answer in plain words: what it proposes and "
            "why, or the recommendation when the athlete asks a question."
        )
    )
    summary: str = pydantic.Field(
        default="",
        description=(
            "At most three plain sentences for the top of the diff: "
            "what changes and why. Empty when nothing changes."
        ),
    )
    operations: list[Operation] = []
