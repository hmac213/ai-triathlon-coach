"""Milestone operations: pin, change, move and remove key weeks."""

import datetime

from coach import dates, library
from coach.models import operations, plan, profile
from coach.ops import common


def _dirty(
    current: plan.Plan, *weeks: datetime.date
) -> tuple[common.DirtyRange, ...]:
    """Marks week targets from the horizon start to the latest week."""
    start = current.horizon_start or min(weeks)
    end = dates.add_days(max(weeks), 6)
    if end < start:
        return ()
    return (common.DirtyRange(start, end, scope="targets"),)


def _check_day(monday: datetime.date, day: datetime.date | None) -> None:
    if day is not None and dates.monday_of(day) != monday:
        raise common.OpError(
            f"milestone day {day.isoformat()} is not in the week of "
            f"{monday.isoformat()}"
        )


def _editable(milestone: plan.Milestone) -> None:
    if milestone.race_name is not None:
        raise common.OpError(
            f"{milestone.title!r} follows the race calendar; change the "
            "race in the season, not the milestone"
        )


def add_milestone(
    current: plan.Plan, op: operations.AddMilestone, ctx: common.OpContext
) -> common.OpResult:
    """Pins a key week or session inside a block.

    Raises:
        OpError: If no block covers the date, or the day is not in the
            week.
    """
    del ctx
    draft = op.milestone
    monday = dates.monday_of(draft.day or draft.week_start)
    _check_day(monday, draft.day)
    block = (
        current.block_for(draft.day)
        if draft.day
        else current.block_in_week(monday)
    )
    if block is None:
        raise common.OpError(
            f"no block covers {(draft.day or monday).isoformat()}; a "
            "milestone belongs to a block"
        )
    milestone = plan.Milestone(
        id=library.new_id("m"),
        block_id=block.id,
        kind=draft.kind,
        title=draft.title,
        week_start=monday,
        day=draft.day,
        targets=draft.targets,
        rationale=draft.rationale,
    )
    current = current.model_copy(
        update={"milestones": [*current.milestones, milestone]}
    )
    return common.OpResult(
        plan=current.normalized(), dirty=_dirty(current, monday)
    )


def _replace(current: plan.Plan, milestone: plan.Milestone) -> plan.Plan:
    milestones = [
        milestone if m.id == milestone.id else m for m in current.milestones
    ]
    return current.model_copy(update={"milestones": milestones})


def update_milestone(
    current: plan.Plan,
    op: operations.UpdateMilestone,
    ctx: common.OpContext,
) -> common.OpResult:
    """Changes a milestone's targets or words; given fields only.

    Raises:
        OpError: If the milestone does not exist or follows a race.
    """
    del ctx
    milestone = common.find_milestone(current, op.milestone_id)
    _editable(milestone)
    update: dict[str, object] = {}
    if op.title is not None:
        update["title"] = op.title
    if op.kind is not None:
        update["kind"] = op.kind
    if op.milestone_rationale is not None:
        update["rationale"] = op.milestone_rationale
    if op.targets is not None:
        update["targets"] = merge_targets(milestone.targets, op.targets)
    current = _replace(current, milestone.model_copy(update=update))
    return common.OpResult(
        plan=current.normalized(),
        dirty=_dirty(current, milestone.week_start),
    )


def merge_targets(
    old: plan.MilestoneTargets, new: plan.MilestoneTargets
) -> plan.MilestoneTargets:
    """Returns `old` with the fields set in `new` replaced.

    New weekly hours without a new TSS clear the old TSS, since the
    old number no longer describes the week.
    """
    changes = new.model_dump(exclude_unset=True, exclude_none=True)
    if "hours_by_sport" in changes and "tss" not in changes:
        changes["tss"] = None
    return plan.MilestoneTargets.model_validate({**old.model_dump(), **changes})


def move_milestone(
    current: plan.Plan, op: operations.MoveMilestone, ctx: common.OpContext
) -> common.OpResult:
    """Moves a milestone to another week (and day).

    Raises:
        OpError: If the milestone does not exist, follows a race, or
            the day is not in the week.
    """
    del ctx
    milestone = common.find_milestone(current, op.milestone_id)
    _editable(milestone)
    monday = dates.monday_of(op.day or op.week_start)
    _check_day(monday, op.day)
    day = op.day
    if day is None and milestone.day is not None:
        day = dates.add_days(monday, milestone.day.weekday())
    moved = milestone.model_copy(update={"week_start": monday, "day": day})
    current = _replace(current, moved)
    return common.OpResult(
        plan=current.normalized(),
        dirty=_dirty(current, milestone.week_start, monday),
    )


def delete_milestone(
    current: plan.Plan,
    op: operations.DeleteMilestone,
    ctx: common.OpContext,
) -> common.OpResult:
    """Removes a milestone.

    Raises:
        OpError: If the milestone does not exist or follows a race.
    """
    del ctx
    milestone = common.find_milestone(current, op.milestone_id)
    _editable(milestone)
    kept = [m for m in current.milestones if m.id != milestone.id]
    current = current.model_copy(update={"milestones": kept})
    return common.OpResult(
        plan=current.normalized(),
        dirty=_dirty(current, milestone.week_start),
    )


def sync_races(current: plan.Plan, races: list[profile.Race]) -> plan.Plan:
    """Keeps one milestone per season race that a block covers.

    Race milestones are created, moved and removed by code so they
    always match the race calendar.

    Args:
        current: The plan.
        races: The season's races.

    Returns:
        The plan with race milestones in step with the races.
    """
    by_name = {m.race_name: m for m in current.milestones if m.race_name}
    kept = [m for m in current.milestones if m.race_name is None]
    for race in races:
        block = current.block_for(race.date)
        if block is None:
            continue
        old = by_name.get(race.name)
        kept.append(
            plan.Milestone(
                id=old.id if old else library.new_id("m"),
                block_id=block.id,
                kind="race",
                title=race.name,
                week_start=dates.monday_of(race.date),
                day=race.date,
                targets=plan.MilestoneTargets(
                    sport=race.sport,
                    duration_min=race.est_duration_min,
                    intensity=f"{race.priority} race, {race.distance}",
                ),
                rationale=race.intent
                or f"{race.priority}-priority race on the season calendar.",
                race_name=race.name,
            )
        )
    return current.model_copy(update={"milestones": kept}).normalized()
