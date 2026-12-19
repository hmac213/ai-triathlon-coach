"""The interface the pipeline uses for every LLM decision."""

import dataclasses
import datetime
from typing import Protocol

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


class Backend(Protocol):
    """An LLM backend. Every method returns validated Pydantic output."""

    name: str

    def interpret(self, data: InterpretInput) -> operations.InterpretResult:
        """Turns a request into operations, each with a rationale."""
        ...

    def fill(self, data: FillInput) -> proposal.FillResult:
        """Writes a workout for every slot."""
        ...

    def critique(self, data: CriticInput) -> proposal.CriticResult:
        """Rules on every violation and lists other concerns."""
        ...
