"""The planning horizon: which weeks get sessions, targets, or neither.

Tiers are counted from the horizon start (the plan's "current week"):
tier 1 holds full sessions, tier 2 holds week targets, tier 3 holds
only blocks and milestones. Weeks before the horizon start are tier 1.
"""

import dataclasses
import datetime

from coach import blocks, dates
from coach.models import common, plan, profile


@dataclasses.dataclass(frozen=True)
class Horizon:
    """Tier boundaries, in weeks from the horizon start.

    Attributes:
        detail_weeks: Weeks that hold full sessions (tier 1).
        target_weeks: Weeks that hold sessions or targets (tiers 1-2).
    """

    detail_weeks: int = 2
    target_weeks: int = 6


def anchor_for(current: plan.Plan, today: datetime.date) -> datetime.date:
    """Returns the Monday the tiers are counted from.

    A stored horizon start wins. Otherwise it is the current week, or
    the first block's week when the plan starts in the future.
    """
    if current.horizon_start is not None:
        return current.horizon_start
    anchor = dates.monday_of(today)
    if current.blocks:
        first = dates.monday_of(min(b.start for b in current.blocks))
        anchor = max(anchor, first)
    return anchor


def tier(monday: datetime.date, anchor: datetime.date, hz: Horizon) -> int:
    """Returns the tier (1, 2 or 3) of the week starting at `monday`."""
    index = (monday - anchor).days // 7
    if index < hz.detail_weeks:
        return 1
    if index < hz.target_weeks:
        return 2
    return 3


def detail_end(anchor: datetime.date, hz: Horizon) -> datetime.date:
    """Returns the last day of tier 1."""
    return dates.add_days(anchor, 7 * hz.detail_weeks - 1)


def target_mondays(anchor: datetime.date, hz: Horizon) -> list[datetime.date]:
    """Returns the Mondays of the tier-2 weeks."""
    return [
        dates.add_days(anchor, 7 * i)
        for i in range(hz.detail_weeks, hz.target_weeks)
    ]


def has_sessions(current: plan.Plan, monday: datetime.date) -> bool:
    """Returns whether a week holds any session that is not a lock."""
    sunday = dates.add_days(monday, 6)
    return any(
        monday <= w.date <= sunday and not w.locked for w in current.workouts
    )


def planning_targets(
    current: plan.Plan,
) -> dict[datetime.date, plan.WeekTarget]:
    """Returns the targets that stand in for sessions.

    A week target counts toward planned load only while its week has no
    sessions of its own (locks aside). Once the week is written, the
    sessions are the plan and the target is only a record.
    """
    return {
        t.week_start: t
        for t in current.week_targets
        if not has_sessions(current, t.week_start)
    }


def week_type(
    current: plan.Plan,
    monday: datetime.date,
    season: profile.Season | None = None,
) -> common.WeekType:
    """Returns the type of a week: its pattern, refined by context."""
    block, pattern = blocks.pattern_on(current, monday)
    week = dates.week_dates(monday)
    if season is not None and any(r.date in week for r in season.races):
        return "race"
    kinds = {
        m.kind
        for m in current.milestones
        if m.week_start == monday and m.day is None
    }
    if "peak_week" in kinds:
        return "peak"
    if "down_week" in kinds:
        return "down"
    if pattern == "load" and block is not None and block.purpose == "taper":
        return "taper"
    return pattern


def effective_athlete(
    athlete: profile.AthleteProfile, current: plan.Plan
) -> profile.AthleteProfile:
    """Returns the profile with the plan's threshold updates applied."""
    if current.thresholds is None:
        return athlete
    return athlete.model_copy(update={"thresholds": current.thresholds})


def load_factor(current: plan.Plan, monday: datetime.date) -> float:
    """Returns the load adjustment for a week; 1.0 when there is none."""
    sunday = dates.add_days(monday, 6)
    factor = 1.0
    for record in current.load_adjustments:
        if record.start <= sunday and record.end >= monday:
            factor = min(factor, record.factor)
    return factor


def disrupted(current: plan.Plan, monday: datetime.date) -> bool:
    """Returns whether a week has missed workouts.

    Such a week says nothing about normal load, so it is not used as
    the reference for the weeks after it.
    """
    sunday = dates.add_days(monday, 6)
    return any(
        w.missed and monday <= w.date <= sunday for w in current.workouts
    )


def _sketch(workout: plan.Workout) -> plan.KeySessionSketch:
    return plan.KeySessionSketch(
        sport=workout.sport,
        kind=workout.kind,
        duration_min=max(10, workout.est_duration_min),
        intensity=workout.purpose,
        title=workout.title,
        day=workout.date,
    )


def convert(
    current: plan.Plan,
    anchor: datetime.date,
    hz: Horizon,
    season: profile.Season | None = None,
) -> plan.Plan:
    """Converts a fully detailed plan to the three tiers.

    Sessions beyond tier 1 are removed, locks excepted. Tier-2 weeks
    keep what their sessions added up to as a week target, with their
    key sessions as sketches. No LLM is involved.

    Args:
        current: A plan with sessions in every week (v1.0).
        anchor: The horizon start.
        hz: Tier boundaries.
        season: The season, for race weeks.

    Returns:
        The plan in tiers, with `horizon_start` set.
    """
    current = current.normalized()
    last = detail_end(anchor, hz)
    targets = [
        t for t in current.week_targets if tier(t.week_start, anchor, hz) == 2
    ]
    have = {t.week_start for t in targets}
    for monday in target_mondays(anchor, hz):
        sunday = dates.add_days(monday, 6)
        week = [
            w
            for w in current.workouts
            if monday <= w.date <= sunday and not w.missed
        ]
        block = current.block_in_week(monday)
        if monday in have or block is None or not week:
            continue
        hours = dict.fromkeys(common.SPORTS, 0.0)
        for workout in week:
            hours[workout.sport] += workout.est_duration_min / 60.0
        keys = [w for w in week if w.is_key_session and not w.locked]
        keys.sort(key=lambda w: (w.intensity != "hard", -w.est_duration_min))
        targets.append(
            plan.WeekTarget(
                week_start=monday,
                block_id=block.id,
                week_type=week_type(current, monday, season),
                hours_by_sport={s: round(h, 1) for s, h in hours.items()},
                tss_target=round(sum(w.est_tss for w in week)),
                key_sessions=sorted(
                    (_sketch(w) for w in keys[:3]),
                    key=lambda k: k.day or monday,
                ),
                rationale=(
                    "Carried over from the sessions planned before the "
                    "plan moved to tiers."
                ),
            )
        )
    kept = [w for w in current.workouts if w.date <= last or w.locked]
    return current.model_copy(
        update={
            "workouts": kept,
            "week_targets": targets,
            "horizon_start": anchor,
        }
    ).normalized()
