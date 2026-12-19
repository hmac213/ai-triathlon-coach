"""Fit step: code trims easy volume so weekly load matches the block.

The fill step chooses workouts; their exact TSS is only known after.
This step scales the flexible part of easy and long sessions so that
down weeks land on their TSS target and load weeks stay inside the CTL
ramp limit, without dropping a sport below its weekly hours floor.
"""

import datetime

from coach import blocks, dates, library
from coach.load import fitness
from coach.models import common, plan
from coach.ops import common as ops_common

_RAMP_MARGIN = 0.4
_MIN_FACTOR = 0.6
_MAX_FACTOR = 1.3
_MIN_MINUTES = {"bike": 40, "run": 25, "swim": 25}


def _scalable(workout: plan.Workout, new_ids: set[str]) -> bool:
    return (
        workout.id in new_ids
        and workout.flex_step is not None
        and not workout.is_key_session
        and workout.intensity != "hard"
        and workout.sport != "strength"
    )


def _scale_week(
    current: plan.Plan,
    monday: datetime.date,
    target_tss: float,
    floors: dict[common.Sport, float],
    new_ids: set[str],
    ctx: ops_common.OpContext,
) -> plan.Plan:
    """Scales the week's flexible workouts toward `target_tss`."""
    sunday = dates.add_days(monday, 6)
    week = [w for w in current.workouts if monday <= w.date <= sunday]
    flex = [w for w in week if _scalable(w, new_ids)]
    flex_tss = sum(w.est_tss for w in flex)
    if not flex or flex_tss <= 0:
        return current
    total = sum(w.est_tss for w in week)
    factor = 1.0 + (target_tss - total) / flex_tss
    factor = min(_MAX_FACTOR, max(_MIN_FACTOR, factor))
    replaced: dict[str, plan.Workout] = {}
    for sport in ("bike", "run", "swim"):
        mine = [w for w in flex if w.sport == sport]
        if not mine:
            continue
        hours = sum(w.est_duration_min for w in week if w.sport == sport)
        flex_minutes = sum(w.est_duration_min for w in mine)
        sport_factor = factor
        floor = floors.get(sport)
        if floor is not None and factor < 1.0:
            fixed = hours - flex_minutes
            needed = (floor * 60.0 + 3 - fixed) / flex_minutes
            sport_factor = min(1.0, max(factor, needed))
        for workout in mine:
            minutes = max(
                _MIN_MINUTES[sport],
                round(workout.est_duration_min * sport_factor / 5.0) * 5,
            )
            if minutes != workout.est_duration_min:
                replaced[workout.id] = library.rescale(
                    workout, minutes, ctx.athlete, ctx.rules
                )
    workouts = [replaced.get(w.id, w) for w in current.workouts]
    return current.model_copy(update={"workouts": workouts})


def fit(
    current: plan.Plan, new_ids: set[str], ctx: ops_common.OpContext
) -> plan.Plan:
    """Adjusts newly written weeks to their load targets.

    Args:
        current: A normalized plan with finalized workouts.
        new_ids: Ids of workouts written in this request; only these
            are scaled.
        ctx: Profile, rules, library.

    Returns:
        The plan with easy volume trimmed or extended where needed.
    """
    mondays = sorted(
        {dates.monday_of(w.date) for w in current.workouts if w.id in new_ids}
    )
    rules = ctx.rules
    for monday in mondays:
        block, pattern = blocks.pattern_on(current, monday)
        if block is None:
            continue
        sunday = dates.add_days(monday, 6)
        full = block.start <= monday and block.end >= sunday
        for _ in range(4):
            totals = fitness.weekly_totals(current.workouts, ctx.athlete)
            week = totals[monday]
            raced = any(monday <= r.date <= sunday for r in ctx.season.races)
            if pattern == "down" and not raced:
                previous = _previous_load_tss(current, totals, monday)
                if previous is None or not full:
                    break
                low, high = rules.down_week_tss_range
                target = previous * (low + high) / 2.0
                if low <= week.tss / previous <= high:
                    break
                floors: dict[common.Sport, float] = {}
            elif pattern == "load":
                limit = rules.ctl_ramp_max_per_week - _RAMP_MARGIN
                ramp = week.ctl_ramp or 0.0
                if ramp <= limit:
                    break
                gain = 1.0 - (1.0 - 1.0 / fitness.CTL_DAYS) ** 7
                target = week.tss - 7.0 * (ramp - limit) / gain
                floors = (
                    {s: lo for s, (lo, _) in _targets(ctx).items()}
                    if full
                    else {}
                )
            else:
                break
            updated = _scale_week(current, monday, target, floors, new_ids, ctx)
            if updated is current or updated == current:
                break
            current = updated
    return current


def _targets(
    ctx: ops_common.OpContext,
) -> dict[common.Sport, tuple[float, float]]:
    return ctx.athlete.weekly_hours_target


def _previous_load_tss(
    current: plan.Plan,
    totals: dict[datetime.date, fitness.WeekTotals],
    monday: datetime.date,
) -> float | None:
    """Returns the TSS of the nearest earlier load week, if adjacent."""
    week = dates.add_days(monday, -7)
    while week in totals and totals[week].tss > 0:
        _, pattern = blocks.pattern_on(current, week)
        if pattern == "load":
            return totals[week].tss
        week = dates.add_days(week, -7)
    return None
