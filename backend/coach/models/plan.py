"""The plan: blocks (intent layer) and dated workouts (concrete layer)."""

import datetime
from typing import Annotated, Literal

import pydantic

from coach.models import common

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
        return plan.model_copy(update={"workouts": workouts})
