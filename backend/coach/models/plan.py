"""The plan: blocks (intent layer) and dated workouts (concrete layer)."""

import datetime
from typing import Annotated, Literal

import pydantic

from coach.models import common, profile

TargetType = Literal[
    "pct_ftp", "pct_threshold_pace", "pct_css", "hr_zone", "rpe"
]
BlockPurpose = Literal[
    "base",
    "build",
    "speed",
    "vo2",
    "race_specific",
    "taper",
    "recovery",
    "transition",
    "custom",
]
IntensityDistribution = Literal["polarized", "pyramidal", "threshold", "custom"]
LoadShape = Literal["ramp", "flat", "front_loaded", "step_down", "custom"]
Intensity = Literal["easy", "moderate", "hard"]
MilestoneKind = Literal[
    "peak_week",
    "key_session",
    "test",
    "race_sim",
    "down_week",
    "race",
    "custom",
]


class Target(common.CoachModel):
    """An intensity target relative to a threshold.

    Percent types are percentages of threshold power or threshold speed
    (105 means 5% above threshold). `hr_zone` is 1-5, `rpe` is 0-10
    where 0 means rest.
    """

    type: TargetType
    low: float
    high: float

    @pydantic.model_validator(mode="after")
    def _check_range(self) -> "Target":
        if self.low > self.high:
            raise ValueError("target low must not exceed high")
        if self.low < 0:
            raise ValueError("target must not be negative")
        return self


class IntervalStep(common.CoachModel):
    """One interval with a duration or a distance."""

    kind: Literal["interval"] = "interval"
    duration_sec: int | None = pydantic.Field(default=None, gt=0)
    distance_m: float | None = pydantic.Field(default=None, gt=0)
    target: Target
    cadence_rpm: tuple[int, int] | None = None
    note: str | None = None

    @pydantic.model_validator(mode="after")
    def _check_length(self) -> "IntervalStep":
        if (self.duration_sec is None) == (self.distance_m is None):
            raise ValueError(
                "an interval needs exactly one of durationSec, distanceM"
            )
        return self


class RepeatStep(common.CoachModel):
    """A set of steps repeated a number of times. Nestable."""

    kind: Literal["repeat"] = "repeat"
    times: int = pydantic.Field(ge=1, le=100)
    steps: list["Step"] = pydantic.Field(min_length=1)


Step = Annotated[
    IntervalStep | RepeatStep, pydantic.Field(discriminator="kind")
]
RepeatStep.model_rebuild()


class Block(common.CoachModel):
    """A date range with attributes that say why."""

    id: str
    name: str
    start: datetime.date
    end: datetime.date
    purpose: BlockPurpose
    sport_emphasis: dict[common.Sport, float]
    intensity_distribution: IntensityDistribution
    load_shape: LoadShape
    week_pattern: list[common.WeekPattern] | None = None
    key_sessions: list[str]
    template_id: str | None = None
    rationale: str
    key_session_specs: list[common.KeySessionSpec] = []
    week_key_sessions: list[list[common.KeySessionSpec]] | None = None

    @pydantic.model_validator(mode="after")
    def _check_dates(self) -> "Block":
        if self.start > self.end:
            raise ValueError("block start must not be after end")
        return self


class Workout(common.CoachModel):
    """A dated workout. Duration, TSS and intensity are computed."""

    id: str
    date: datetime.date
    sport: common.Sport
    title: str = pydantic.Field(min_length=1)
    purpose: str = pydantic.Field(min_length=1)
    description: str = pydantic.Field(min_length=1)
    is_key_session: bool = False
    steps: list[Step] = pydantic.Field(min_length=1)
    est_duration_min: int = 0
    est_tss: float = 0.0
    block_id: str | None = None
    kind: str = "endurance"
    intensity: Intensity = "easy"
    library_id: str | None = None
    flex_step: int | None = None
    locked: bool = False
    milestone_id: str | None = None
    missed: bool = False


class StepView(common.CoachModel):
    """One line of a workout's step list, with resolved targets."""

    depth: int
    is_repeat: bool = False
    times: int | None = None
    length: str = ""
    target: str = ""
    cadence: str | None = None
    note: str | None = None


class KeySessionSketch(common.CoachModel):
    """A key session described without intervals.

    Attributes:
        sport: The sport.
        kind: A library kind where one fits (e.g. "vo2", "long"), so
            the session can be written later; free text otherwise.
        duration_min: Planned duration.
        intensity: Plain words, e.g. "Z2" or "5x4 min at 115-120% FTP".
        milestone_id: The milestone this session is, if any.
        title: A short label for the calendar.
        day: The likely day; the session may move when it is written.
    """

    sport: common.Sport
    kind: str
    duration_min: int = pydantic.Field(ge=10, le=900)
    intensity: str
    milestone_id: str | None = None
    title: str = ""
    day: datetime.date | None = None


class WeekTarget(common.CoachModel):
    """Tier 2: what a week must add up to, not its sessions."""

    week_start: datetime.date
    block_id: str
    week_type: common.WeekType
    hours_by_sport: dict[common.Sport, float]
    tss_target: int = pydantic.Field(ge=0)
    key_sessions: list[KeySessionSketch]
    rationale: str


class MilestoneTargets(common.CoachModel):
    """Rough targets. Every field is optional."""

    hours_by_sport: dict[common.Sport, float] | None = None
    tss: int | None = None
    sport: common.Sport | None = None
    duration_min: int | None = None
    distance_km: float | None = None
    intensity: str | None = None
    practice: list[str] = []


class Milestone(common.CoachModel):
    """A pinned key week or session that the plan builds toward.

    `day` is set for a session and None for a whole week. `race_name`
    is set on the milestones code creates for the season's races.
    """

    id: str
    block_id: str
    kind: MilestoneKind
    title: str = pydantic.Field(min_length=1)
    week_start: datetime.date
    day: datetime.date | None = None
    targets: MilestoneTargets = MilestoneTargets()
    rationale: str
    race_name: str | None = None


class LoadAdjustment(common.CoachModel):
    """A temporary scale on weekly load, e.g. easing back after illness."""

    id: str
    start: datetime.date
    end: datetime.date
    factor: float = pydantic.Field(gt=0, le=1.5)
    reason: str


class Emphasis(common.CoachModel):
    """A focus added over a date range, across blocks."""

    id: str
    start: datetime.date
    end: datetime.date
    sport: common.Sport
    kind: str
    focus: str
    sessions_per_week: int = 1


class Reweight(common.CoachModel):
    """A sport-emphasis override over a date range, across blocks."""

    id: str
    start: datetime.date
    end: datetime.date
    sport_emphasis: dict[common.Sport, float]


class AcceptedException(common.CoachModel):
    """A violation the athlete accepted, up to the recorded value."""

    key: str
    rule: str
    excess: float
    reason: str


class Plan(common.CoachModel):
    """The whole plan state."""

    blocks: list[Block] = []
    workouts: list[Workout] = []
    emphases: list[Emphasis] = []
    reweights: list[Reweight] = []
    exceptions: list[AcceptedException] = []
    week_targets: list[WeekTarget] = []
    milestones: list[Milestone] = []
    load_adjustments: list[LoadAdjustment] = []
    horizon_start: datetime.date | None = None
    thresholds: profile.Thresholds | None = None

    def block_for(self, day: datetime.date) -> Block | None:
        """Returns the block containing `day`, if any."""
        for block in self.blocks:
            if block.start <= day <= block.end:
                return block
        return None

    def normalized(self) -> "Plan":
        """Returns a copy with sorted items and derived block ids."""
        blocks = sorted(self.blocks, key=lambda b: b.start)
        plan = self.model_copy(update={"blocks": blocks})
        workouts = []
        for workout in self.workouts:
            block = plan.block_for(workout.date)
            workouts.append(
                workout.model_copy(
                    update={"block_id": block.id if block else None}
                )
            )
        workouts.sort(key=lambda w: (w.date, w.sport, w.id))
        targets = []
        for target in self.week_targets:
            block = plan.block_in_week(target.week_start)
            if block is not None:
                targets.append(target.model_copy(update={"block_id": block.id}))
        targets.sort(key=lambda t: t.week_start)
        milestones = []
        for milestone in self.milestones:
            block = (
                plan.block_for(milestone.day)
                if milestone.day
                else plan.block_in_week(milestone.week_start)
            )
            milestones.append(
                milestone.model_copy(update={"block_id": block.id})
                if block
                else milestone
            )
        milestones.sort(key=lambda m: (m.day or m.week_start, m.id))
        return plan.model_copy(
            update={
                "workouts": workouts,
                "week_targets": targets,
                "milestones": milestones,
            }
        )

    def block_in_week(self, monday: datetime.date) -> Block | None:
        """Returns the block covering most of the week of `monday`."""
        best: Block | None = None
        most = 0
        for block in self.blocks:
            first = max(block.start, monday)
            last = min(block.end, monday + datetime.timedelta(days=6))
            days = (last - first).days + 1
            if days > most:
                best, most = block, days
        return best

    def target_for(self, monday: datetime.date) -> WeekTarget | None:
        """Returns the week target for the week of `monday`, if any."""
        for target in self.week_targets:
            if target.week_start == monday:
                return target
        return None
