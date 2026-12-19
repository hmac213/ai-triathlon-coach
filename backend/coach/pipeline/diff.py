"""Computes what a proposal changes: workouts, blocks, weekly TSS."""

import collections
import datetime

from coach import dates
from coach.models import plan, proposal


def brief(workout: plan.Workout) -> proposal.WorkoutBrief:
    """Returns the one-line form of a workout."""
    return proposal.WorkoutBrief(
        id=workout.id,
        date=workout.date,
        sport=workout.sport,
        title=workout.title,
        est_duration_min=workout.est_duration_min,
        est_tss=workout.est_tss,
        intensity=workout.intensity,
        is_key_session=workout.is_key_session,
    )


def block_brief(block: plan.Block) -> proposal.BlockBrief:
    """Returns the one-line form of a block."""
    return proposal.BlockBrief(
        id=block.id,
        name=block.name,
        start=block.start,
        end=block.end,
        purpose=block.purpose,
        template_id=block.template_id,
        off_template=block.template_id is None,
        rationale=block.rationale,
    )


def _weekly_tss(workouts: list[plan.Workout]) -> dict[datetime.date, float]:
    out: dict[datetime.date, float] = collections.defaultdict(float)
    for workout in workouts:
        out[dates.monday_of(workout.date)] += workout.est_tss
    return out


def _what_changed(before: plan.Workout, after: plan.Workout) -> str:
    parts = []
    if before.date != after.date:
        days = (after.date - before.date).days
        parts.append(f"moved {days:+d} day{'s' if abs(days) != 1 else ''}")
    if before.steps != after.steps:
        parts.append("structure changed")
    elif before.est_duration_min != after.est_duration_min:
        parts.append("duration changed")
    if before.title != after.title:
        parts.append("renamed")
    if (before.purpose, before.description) != (
        after.purpose,
        after.description,
    ):
        parts.append("text changed")
    return ", ".join(parts)


def compute(before: plan.Plan, after: plan.Plan) -> proposal.Diff:
    """Compares two plans.

    Args:
        before: The plan before the request.
        after: The proposed plan.

    Returns:
        Added, removed and changed workouts and blocks, plus weekly TSS
        before and after for every week that changed.
    """
    old = {w.id: w for w in before.workouts}
    new = {w.id: w for w in after.workouts}
    added = [brief(w) for i, w in new.items() if i not in old]
    removed = [brief(w) for i, w in old.items() if i not in new]
    changed = []
    for workout_id, workout in new.items():
        prior = old.get(workout_id)
        if prior is None:
            continue
        what = _what_changed(prior, workout)
        if what:
            changed.append(
                proposal.WorkoutChange(
                    before=brief(prior), after=brief(workout), what=what
                )
            )
    old_blocks = {b.id: b for b in before.blocks}
    new_blocks = {b.id: b for b in after.blocks}
    blocks_changed = [
        proposal.BlockChange(
            before=block_brief(old_blocks[i]), after=block_brief(b)
        )
        for i, b in new_blocks.items()
        if i in old_blocks and old_blocks[i] != b
    ]
    tss_before = _weekly_tss(before.workouts)
    tss_after = _weekly_tss(after.workouts)
    weekly = [
        proposal.WeekTss(
            week_start=monday,
            before=round(tss_before.get(monday, 0.0)),
            after=round(tss_after.get(monday, 0.0)),
        )
        for monday in sorted(set(tss_before) | set(tss_after))
        if round(tss_before.get(monday, 0.0))
        != round(tss_after.get(monday, 0.0))
    ]
    by_date = lambda b: (b.date, b.sport)  # noqa: E731
    return proposal.Diff(
        added=sorted(added, key=by_date),
        removed=sorted(removed, key=by_date),
        changed=sorted(changed, key=lambda c: by_date(c.after)),
        blocks_added=[
            block_brief(b) for i, b in new_blocks.items() if i not in old_blocks
        ],
        blocks_removed=[
            block_brief(b) for i, b in old_blocks.items() if i not in new_blocks
        ],
        blocks_changed=blocks_changed,
        weekly_tss=weekly,
    )
