"""Shared types for edit operations."""

import dataclasses
import datetime
from typing import Literal

from coach import library
from coach.models import common, plan, profile, proposal


class OpError(ValueError):
    """An operation cannot be applied to the plan as it stands."""


@dataclasses.dataclass(frozen=True)
class OpContext:
    """Read-only inputs every operation may need."""

    athlete: profile.AthleteProfile
    rules: profile.RuleConfig
    library: library.Library
    season: profile.Season


@dataclasses.dataclass(frozen=True)
class DirtyRange:
    """A date range whose workouts must be rebuilt from block attributes.

    Attributes:
        start: First dirty date.
        end: Last dirty date.
        sports: Sports to rebuild; all sports when None.
        scope: "all" rebuilds sessions and week targets; "targets"
            rebuilds only week targets and leaves sessions alone.
    """

    start: datetime.date
    end: datetime.date
    sports: tuple[common.Sport, ...] | None = None
    scope: Literal["all", "targets"] = "all"


@dataclasses.dataclass(frozen=True)
class OpResult:
    """The outcome of one operation.

    Attributes:
        plan: The new plan.
        dirty: Ranges the skeleton step must rebuild.
        slots: Single slots the fill step must write.
        explicit_ids: Workouts the athlete asked for by name; the
            resolve step never rewrites them.
    """

    plan: plan.Plan
    dirty: tuple[DirtyRange, ...] = ()
    slots: tuple[proposal.Slot, ...] = ()
    explicit_ids: tuple[str, ...] = ()


def neutral_emphasis(
    athlete: profile.AthleteProfile,
) -> dict[common.Sport, float]:
    """Returns the sport weights implied by the weekly hour targets."""
    mids = {
        sport: (low + high) / 2.0
        for sport, (low, high) in athlete.weekly_hours_target.items()
    }
    total = sum(mids.values()) or 1.0
    return {
        sport: round(mids.get(sport, 0.0) / total, 4) for sport in common.SPORTS
    }


def find_block(current: plan.Plan, block_id: str) -> plan.Block:
    """Returns the block with `block_id`.

    Raises:
        OpError: If there is no such block.
    """
    for block in current.blocks:
        if block.id == block_id:
            return block
    known = ", ".join(b.id for b in current.blocks) or "none"
    raise OpError(f"no block with id {block_id!r} (blocks: {known})")


def find_workout(current: plan.Plan, workout_id: str) -> plan.Workout:
    """Returns the workout with `workout_id`.

    Raises:
        OpError: If there is no such workout.
    """
    for workout in current.workouts:
        if workout.id == workout_id:
            return workout
    raise OpError(f"no workout with id {workout_id!r}")


def without_workouts(
    current: plan.Plan,
    start: datetime.date,
    end: datetime.date,
    sports: tuple[common.Sport, ...] | None = None,
) -> plan.Plan:
    """Returns the plan without the workouts in a date range.

    Locked workouts always stay.
    """
    kept = [
        w
        for w in current.workouts
        if w.locked
        or not (
            start <= w.date <= end and (sports is None or w.sport in sports)
        )
    ]
    return current.model_copy(update={"workouts": kept})


def find_milestone(current: plan.Plan, milestone_id: str) -> plan.Milestone:
    """Returns the milestone with `milestone_id`.

    Raises:
        OpError: If there is no such milestone.
    """
    for milestone in current.milestones:
        if milestone.id == milestone_id:
            return milestone
    known = ", ".join(m.id for m in current.milestones) or "none"
    raise OpError(f"no milestone with id {milestone_id!r} (have: {known})")


def require_unlocked(workout: plan.Workout) -> None:
    """Refuses to touch a locked workout.

    Raises:
        OpError: If the workout is locked.
    """
    if workout.locked:
        raise OpError(
            f"{workout.title!r} on {workout.date.isoformat()} is locked "
            "by the athlete; plan around it, or ask them to unlock it"
        )
