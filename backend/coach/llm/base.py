"""The interface the pipeline uses for every LLM decision."""

import dataclasses
import datetime
from typing import Protocol

from coach import horizon as horizon_lib
from coach import library
from coach.models import operations, plan, profile, proposal


class LlmError(RuntimeError):
    """The LLM backend could not produce a usable answer."""


@dataclasses.dataclass(frozen=True)
class InterpretInput:
    """Everything the interpret step sees."""

    request: str
    today: datetime.date
    athlete: profile.AthleteProfile
    season: profile.Season
    rules: profile.RuleConfig
    plan: plan.Plan
    library: library.Library
    error: str = ""
    anchor: datetime.date | None = None
    horizon: horizon_lib.Horizon = horizon_lib.Horizon()


@dataclasses.dataclass(frozen=True)
class FillInput:
    """Everything the fill step sees for one batch of slots."""

    request: str
    athlete: profile.AthleteProfile
    plan: plan.Plan
    slots: list[proposal.Slot]
    library: library.Library
    feedback: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True)
class SketchInput:
    """Everything the sketch step sees: tier-2 weeks drafted by code.

    Attributes:
        request: The athlete's request, or the trigger.
        athlete: The profile.
        season: The season.
        plan: The plan, without targets for the drafted weeks.
        drafts: Code's draft per week. Week type and TSS are fixed;
            hours, key sessions and rationale are the LLM's to write.
        library: The workout library, for valid session kinds.
        feedback: Validation errors from a previous attempt.
    """

    request: str
    athlete: profile.AthleteProfile
    season: profile.Season
    drafts: list[plan.WeekTarget]
    plan: plan.Plan
    library: library.Library
    feedback: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True)
class CriticInput:
    """Everything the critic sees."""

    request: str
    today: datetime.date
    athlete: profile.AthleteProfile
    season: profile.Season
    rules: profile.RuleConfig
    operations: list[operations.Operation]
    plan_before: plan.Plan
    plan_after: plan.Plan
    diff: proposal.Diff
    violations: list[proposal.Violation]
    explicit_ids: tuple[str, ...] = ()
    source: proposal.ProposalSource = "request"


class Backend(Protocol):
    """An LLM backend. Every method returns validated Pydantic output."""

    name: str

    def interpret(self, data: InterpretInput) -> operations.InterpretResult:
        """Turns a request into operations, each with a rationale."""
        ...

    def fill(self, data: FillInput) -> proposal.FillResult:
        """Writes a workout for every slot."""
        ...

    def sketch(self, data: SketchInput) -> proposal.SketchResult:
        """Writes hours, key-session sketches and a rationale per week."""
        ...

    def critique(self, data: CriticInput) -> proposal.CriticResult:
        """Rules on every violation and lists other concerns."""
        ...
