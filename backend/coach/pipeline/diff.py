"""Computes what a proposal changes: workouts, blocks, weekly TSS."""

import collections
import datetime

from coach import dates, horizon, render
from coach.load import fitness
from coach.models import common, plan, profile, proposal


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
    if before.locked != after.locked:
        parts.append("locked" if after.locked else "unlocked")
    if before.missed != after.missed:
        parts.append("marked missed")
    if not parts and before.est_tss != after.est_tss:
        parts.append("load recomputed")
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


def _totals(
    totals: dict[datetime.date, fitness.WeekTotals], monday: datetime.date
) -> proposal.WeekTotals:
    week = totals.get(monday)
    hours = week.hours if week else dict.fromkeys(common.SPORTS, 0.0)
    return proposal.WeekTotals(
        hours={s: round(h, 1) for s, h in hours.items()},
        total_hours=round(sum(hours.values()), 1),
        tss=round(week.tss) if week else 0,
    )


def _session_changes(
    old: list[plan.Workout],
    new: list[plan.Workout],
    athlete_before: profile.AthleteProfile,
    athlete_after: profile.AthleteProfile,
    start: datetime.date,
) -> list[proposal.SessionChange]:
    retargeted = athlete_before.thresholds != athlete_after.thresholds
    before = {w.id: w for w in old}
    after = {w.id: w for w in new}
    out = []
    for workout_id, workout in after.items():
        prior = before.get(workout_id)
        if prior is None:
            out.append(proposal.SessionChange(status="added", after=workout))
            continue
        what = _what_changed(prior, workout)
        upcoming = workout.date >= start and not workout.missed
        if not what and retargeted and upcoming:
            shown = render.step_views(prior.steps, prior, athlete_before)
            now = render.step_views(workout.steps, workout, athlete_after)
            if shown != now:
                what = "same session, targets from the new thresholds"
        if not what:
            out.append(
                proposal.SessionChange(
                    status="unchanged", before=prior, after=workout
                )
            )
            continue
        out.append(
            proposal.SessionChange(
                status="changed",
                before=prior,
                after=workout,
                what=what,
                before_steps=render.step_views(
                    prior.steps, prior, athlete_before
                ),
                after_steps=render.step_views(
                    workout.steps, workout, athlete_after
                ),
            )
        )
    for workout_id, workout in before.items():
        if workout_id not in after:
            out.append(proposal.SessionChange(status="removed", before=workout))

    def order(change: proposal.SessionChange) -> tuple[datetime.date, str]:
        workout = change.after or change.before
        assert workout is not None
        return (workout.date, workout.sport)

    return sorted(out, key=order)


def week_diffs(
    before: plan.Plan,
    after: plan.Plan,
    athlete: profile.AthleteProfile,
    anchor: datetime.date,
    hz: horizon.Horizon,
    today: datetime.date | None = None,
) -> list[proposal.WeekDiff]:
    """Builds the diff menu's calendar preview: affected weeks only.

    A week is affected when a session was added, removed or changed,
    or its week target changed. Each affected week lists all of its
    sessions (unchanged ones too, for context) and its totals before
    and after.

    Args:
        before: The plan before the proposal.
        after: The proposed plan.
        athlete: The profile, for the seed fitness and display units.
        anchor: The proposed plan's horizon start.
        hz: Tier boundaries.
        today: The date of the proposal. New thresholds show as a
            change only on sessions from this date on.

    Returns:
        One entry per affected week, in date order.
    """
    athlete_before = horizon.effective_athlete(athlete, before)
    athlete_after = horizon.effective_athlete(athlete, after)
    old: dict[datetime.date, list[plan.Workout]] = collections.defaultdict(list)
    new: dict[datetime.date, list[plan.Workout]] = collections.defaultdict(list)
    for workout in before.workouts:
        old[dates.monday_of(workout.date)].append(workout)
    for workout in after.workouts:
        new[dates.monday_of(workout.date)].append(workout)
    targets_old = horizon.planning_targets(before)
    targets_new = horizon.planning_targets(after)
    totals_old = fitness.plan_totals(before, athlete_before)
    totals_new = fitness.plan_totals(after, athlete_after)
    out = []
    mondays = set(old) | set(new) | set(targets_old) | set(targets_new)
    for monday in sorted(mondays):
        sessions = _session_changes(
            old.get(monday, []),
            new.get(monday, []),
            athlete_before,
            athlete_after,
            today or anchor,
        )
        target_before = targets_old.get(monday)
        target_after = targets_new.get(monday)
        touched = any(s.status != "unchanged" for s in sessions)
        if not touched and target_before == target_after:
            continue
        block = after.block_in_week(monday) or before.block_in_week(monday)
        out.append(
            proposal.WeekDiff(
                week_start=monday,
                tier=horizon.tier(monday, anchor, hz),
                block_name=block.name if block else None,
                sessions=sessions,
                target_before=target_before,
                target_after=target_after,
                totals_before=_totals(totals_old, monday),
                totals_after=_totals(totals_new, monday),
            )
        )
    return out


def _apply_suggestion(
    milestone: plan.Milestone, suggestion: proposal.MilestoneSuggestion
) -> plan.Milestone:
    update: dict[str, object] = {}
    if suggestion.week_start is not None or suggestion.day is not None:
        monday = dates.monday_of(suggestion.day or suggestion.week_start)  # type: ignore[arg-type]
        day = suggestion.day
        if day is None and milestone.day is not None:
            day = dates.add_days(monday, milestone.day.weekday())
        update.update(week_start=monday, day=day)
    if suggestion.targets is not None:
        changes = suggestion.targets.model_dump(
            exclude_unset=True, exclude_none=True
        )
        if "hours_by_sport" in changes and "tss" not in changes:
            changes["tss"] = None
        update["targets"] = plan.MilestoneTargets.model_validate(
            {**milestone.targets.model_dump(), **changes}
        )
    return milestone.model_copy(update=update)


def milestone_changes(
    before: plan.Plan,
    after: plan.Plan,
    reasons: dict[str, str],
    suggestions: list[proposal.MilestoneSuggestion],
    violations: list[proposal.Violation],
) -> list[proposal.MilestoneChange]:
    """Lists every milestone change as its own row.

    Changes already in the proposed plan come first. Moving, resizing
    or deleting an existing milestone needs the athlete's check mark;
    race milestones follow the calendar and need none. The critic's
    suggestions follow: they are not in the proposed plan, and apply
    only if approved.

    Args:
        before: The plan before the proposal.
        after: The proposed plan.
        reasons: The rationale of the operation that touched each
            milestone, by milestone id.
        suggestions: The critic's proposed milestone changes.
        violations: Open violations, to link suggestions to the
            `milestone_unreachable` violations they would resolve.

    Returns:
        The rows, in date order within each group.
    """
    old = {m.id: m for m in before.milestones}
    new = {m.id: m for m in after.milestones}
    out = []
    for milestone_id, milestone in new.items():
        prior = old.get(milestone_id)
        if prior is None:
            out.append(
                proposal.MilestoneChange(
                    id=f"add-{milestone_id}",
                    op="add",
                    after=milestone,
                    reason=reasons.get(milestone_id, milestone.rationale),
                )
            )
            continue
        moved = (prior.week_start, prior.day) != (
            milestone.week_start,
            milestone.day,
        )
        same = prior.model_copy(update={"block_id": milestone.block_id})
        if same == milestone:
            continue
        op: proposal.MilestoneOp = "move" if moved else "update"
        out.append(
            proposal.MilestoneChange(
                id=f"{op}-{milestone_id}",
                op=op,
                before=prior,
                after=milestone,
                reason=reasons.get(milestone_id, ""),
                needs_check=milestone.race_name is None,
            )
        )
    for milestone_id, prior in old.items():
        if milestone_id not in new:
            out.append(
                proposal.MilestoneChange(
                    id=f"delete-{milestone_id}",
                    op="delete",
                    before=prior,
                    reason=reasons.get(milestone_id, ""),
                    needs_check=prior.race_name is None,
                )
            )
    seen = set()
    for suggestion in suggestions:
        current = new.get(suggestion.milestone_id)
        if current is None or current.race_name is not None:
            continue
        if suggestion.milestone_id in seen:
            continue
        proposed = _apply_suggestion(current, suggestion)
        if proposed == current:
            continue
        seen.add(suggestion.milestone_id)
        moved = proposed.week_start != current.week_start
        key = f"milestone_unreachable:{current.id}"
        out.append(
            proposal.MilestoneChange(
                id=f"suggest-{current.id}",
                op="move" if moved else "update",
                before=current,
                after=proposed,
                reason=suggestion.reason,
                origin="coach",
                applied=False,
                resolves=[v.id for v in violations if v.key == key],
            )
        )
    return out
