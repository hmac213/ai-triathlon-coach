"""Slots, violations, rulings, diffs, proposals, and patches."""

import datetime
from typing import Literal

import pydantic

from coach.models import common, profile
from coach.models import operations as ops_models
from coach.models import plan as plan_models

RulingKind = Literal["EXCEPTION", "LIFT", "FAIL"]
Severity = Literal["info", "warn"]


class Slot(common.CoachModel):
    """A place in the skeleton that the fill step writes a workout for."""

    id: str
    date: datetime.date
    sport: common.Sport
    kind: str
    is_key_session: bool = False
    target_duration_min: int | None = None
    library_id: str | None = None
    note: str = ""
    week_pattern: common.WeekPattern = "load"


class FilledSlot(common.CoachModel):
    """The fill step's answer for one slot."""

    slot_id: str
    library_id: str | None = pydantic.Field(
        default=None,
        description="Library workout to use. Preferred over custom steps.",
    )
    steps: list[plan_models.Step] | None = pydantic.Field(
        default=None,
        description="Custom steps. Only when no library workout fits.",
    )
    title: str | None = None
    purpose: str | None = None
    description: str | None = None


class FillResult(common.CoachModel):
    """Structured output of the fill step."""

    workouts: list[FilledSlot]


class Violation(common.CoachModel):
    """A hard-rule violation found by the checker."""

    id: str
    rule: str
    key: str
    week_start: datetime.date
    dates: list[datetime.date] = []
    workout_ids: list[str] = []
    value: float
    limit: float
    excess: float = pydantic.Field(
        description="How far past the limit; larger is worse."
    )
    message: str


class LiftScope(common.CoachModel):
    """Where a LIFT applies: a date range, or permanent when absent."""

    start: datetime.date | None = None
    end: datetime.date | None = None


class Ruling(common.CoachModel):
    """The critic's ruling on one violation."""

    violation_id: str
    ruling: RulingKind
    reason: str = pydantic.Field(
        description=(
            "Tied to the athlete's profile, the request, or the block."
        )
    )
    lift_scope: LiftScope | None = None
    overridden: bool = False


class CriticNote(common.CoachModel):
    """A concern that is not a rule violation."""

    severity: Severity
    message: str
    suggested_fix: str = ""


class CriticResult(common.CoachModel):
    """Structured output of the critic step."""

    rulings: list[Ruling] = []
    notes: list[CriticNote] = []
    summary: str = ""


class WorkoutBrief(common.CoachModel):
    """A workout in one line, for diffs."""

    id: str
    date: datetime.date
    sport: common.Sport
    title: str
    est_duration_min: int
    est_tss: float
    intensity: plan_models.Intensity
    is_key_session: bool


class WorkoutChange(common.CoachModel):
    """A workout that exists before and after, but differs."""

    before: WorkoutBrief
    after: WorkoutBrief
    what: str


class BlockBrief(common.CoachModel):
    """A block in one line, for diffs."""

    id: str
    name: str
    start: datetime.date
    end: datetime.date
    purpose: str
    template_id: str | None = None
    off_template: bool = False
    rationale: str = ""


class BlockChange(common.CoachModel):
    """A block that exists before and after, but differs."""

    before: BlockBrief
    after: BlockBrief


class WeekTss(common.CoachModel):
    """Weekly TSS before and after a proposal."""

    week_start: datetime.date
    before: float
    after: float


class Diff(common.CoachModel):
    """What a proposal changes."""

    added: list[WorkoutBrief] = []
    removed: list[WorkoutBrief] = []
    changed: list[WorkoutChange] = []
    blocks_added: list[BlockBrief] = []
    blocks_removed: list[BlockBrief] = []
    blocks_changed: list[BlockChange] = []
    weekly_tss: list[WeekTss] = []


ProposalStatus = Literal["pending", "failed", "answer", "accepted", "rejected"]


class Proposal(common.CoachModel):
    """A proposed change: the diff, the rulings, the critic's notes."""

    id: str
    created_at: datetime.datetime
    request: str
    reply: str
    operations: list[ops_models.Operation] = []
    status: ProposalStatus
    diff: Diff = Diff()
    violations: list[Violation] = []
    rulings: list[Ruling] = []
    notes: list[CriticNote] = []
    critic_summary: str = ""
    fill_attempts: int = 0
    llm_backend: str = ""
    plan_after: plan_models.Plan | None = pydantic.Field(
        default=None, exclude=True
    )


class Patch(common.CoachModel):
    """An accepted change, with everything needed to audit or undo it."""

    id: int = 0
    created_at: datetime.datetime
    request: str
    reply: str = ""
    operations: list[ops_models.Operation]
    violations: list[Violation]
    rulings: list[Ruling]
    notes: list[CriticNote]
    overridden: bool = False
    override_reason: str = ""
    undone: bool = False


class State(common.CoachModel):
    """Everything an accepted patch can change."""

    plan: plan_models.Plan = plan_models.Plan()
    rules: profile.RuleConfig = profile.RuleConfig()
