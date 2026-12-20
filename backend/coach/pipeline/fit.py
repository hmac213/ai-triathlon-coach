"""Fit step: code trims easy volume so weekly load matches the block.

The fill step chooses workouts; their exact TSS is only known after.
This step scales the flexible part of easy and long sessions so that
down weeks land on their TSS target and load weeks stay inside the CTL
ramp limit, without dropping a sport below its weekly hours floor.
"""

import datetime
import math

from coach import blocks, dates, horizon, library
from coach.load import fitness
from coach.load import rules as rule_checks
from coach.models import common, plan
from coach.ops import common as ops_common

_RAMP_MARGIN = 0.4
_MIN_FACTOR = 0.6
_MAX_FACTOR = 1.3
# How close to a week target's TSS the sessions are scaled.
_TARGET_BAND = 0.05
_MIN_MINUTES = {"bike": 40, "run": 25, "swim": 25}


def _scalable(workout: plan.Workout, new_ids: set[str]) -> bool:
    return (
        workout.id in new_ids
        and not workout.locked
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
    ceilings: dict[common.Sport, float] | None = None,
) -> plan.Plan:
    """Scales the week's flexible workouts toward `target_tss`.

    `floors` and `ceilings` are weekly hours per sport that scaling
    does not cross.
    """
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
        ceiling = (ceilings or {}).get(sport)
        if ceiling is not None:
            room = (ceiling * 60.0 - (hours - flex_minutes)) / flex_minutes
            sport_factor = min(sport_factor, max(_MIN_FACTOR, room))
        floor = floors.get(sport)
        if floor is not None and sport_factor < 1.0:
            fixed = hours - flex_minutes
            needed = (floor * 60.0 + 3 - fixed) / flex_minutes
            sport_factor = min(1.0, max(sport_factor, needed))
        for workout in mine:
            scaled = workout.est_duration_min * sport_factor / 5.0
            # Under a ceiling, round down so the week stays under it.
            steps = math.floor(scaled) if ceiling is not None else round(scaled)
            minutes = max(_MIN_MINUTES[sport], steps * 5)
            if minutes != workout.est_duration_min:
                replaced[workout.id] = library.rescale(
                    workout, minutes, ctx.athlete, ctx.rules
                )
    workouts = [replaced.get(w.id, w) for w in current.workouts]
    return current.model_copy(update={"workouts": workouts})


def fit(
    current: plan.Plan,
    new_ids: set[str],
    ctx: ops_common.OpContext,
    targets: dict[datetime.date, plan.WeekTarget] | None = None,
) -> plan.Plan:
    """Adjusts newly written weeks to their load targets.

    Args:
        current: A normalized plan with finalized workouts.
        new_ids: Ids of workouts written in this request; only these
            are scaled.
        ctx: Profile, rules, library.
        targets: Week targets the weeks were written from, by Monday.
            Such a week is scaled to its target's TSS.

    Returns:
        The plan with easy volume trimmed or extended where needed.
    """
    mondays = sorted(
        {dates.monday_of(w.date) for w in current.workouts if w.id in new_ids}
    )
    rules = ctx.rules
    targets = targets or {}
    for monday in mondays:
        block, pattern = blocks.pattern_on(current, monday)
        if block is None:
            continue
        aim = targets.get(monday)
        if aim is not None and aim.tss_target > 0:
            for _ in range(4):
                totals = fitness.weekly_totals(current.workouts, ctx.athlete)
                share = totals[monday].tss / aim.tss_target
                if abs(share - 1.0) <= _TARGET_BAND:
                    break
                least, most = _hour_limits(
                    current, monday, pattern, totals, ctx
                )
                updated = _scale_week(
                    current, monday, aim.tss_target, least, new_ids, ctx, most
                )
                if updated == current:
                    break
                current = updated
            if pattern == "load":
                current = _hold_ramp(current, monday, new_ids, ctx)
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
    for monday in mondays:
        if monday in targets:
            current = _trim_run(current, monday, new_ids, ctx)
    return current


def _hold_ramp(
    current: plan.Plan,
    monday: datetime.date,
    new_ids: set[str],
    ctx: ops_common.OpContext,
) -> plan.Plan:
    """Trims a week written from a target back under the CTL ramp limit.

    Landing a few TSS over the target can be enough to break the ramp
    rule; the ramp rule wins over the target and the hour floors.
    """
    limit = ctx.rules.ctl_ramp_max_per_week - _RAMP_MARGIN
    for _ in range(4):
        totals = fitness.weekly_totals(current.workouts, ctx.athlete)
        week = totals[monday]
        ramp = week.ctl_ramp or 0.0
        if ramp <= limit:
            break
        aim = week.tss - 7.0 * (ramp - limit) / fitness.week_gain()
        updated = _scale_week(current, monday, aim, {}, new_ids, ctx)
        if updated == current:
            break
        current = updated
    return current


def _trim_run(
    current: plan.Plan,
    monday: datetime.date,
    new_ids: set[str],
    ctx: ops_common.OpContext,
) -> plan.Plan:
    """Shaves minutes off easy runs until the run-increase rule holds.

    Durations are rounded to 5 minutes when sessions are written, which
    can carry a week a few minutes past the limit.
    """
    sunday = dates.add_days(monday, 6)
    for _ in range(6):
        totals = fitness.weekly_totals(current.workouts, ctx.athlete)
        _, ceilings = _hour_limits(current, monday, "down", totals, ctx)
        cap = ceilings.get("run")
        if cap is None or totals[monday].hours["run"] <= cap + 0.04:
            break
        runs = [
            w
            for w in current.workouts
            if monday <= w.date <= sunday
            and w.sport == "run"
            and _scalable(w, new_ids)
            and w.est_duration_min - 5 >= _MIN_MINUTES["run"]
        ]
        if not runs:
            break
        longest = max(runs, key=lambda w: w.est_duration_min)
        shorter = library.rescale(
            longest, longest.est_duration_min - 5, ctx.athlete, ctx.rules
        )
        workouts = [
            shorter if w.id == longest.id else w for w in current.workouts
        ]
        current = current.model_copy(update={"workouts": workouts})
    return current


def _hour_limits(
    current: plan.Plan,
    monday: datetime.date,
    pattern: common.WeekPattern,
    totals: dict[datetime.date, fitness.WeekTotals],
    ctx: ops_common.OpContext,
) -> tuple[dict[common.Sport, float], dict[common.Sport, float]]:
    """Returns weekly hour floors and ceilings for a week on a target.

    A normal load week stays inside the profile's hour ranges. Running
    never passes what the run-increase rule allows.
    """
    floors: dict[common.Sport, float] = {}
    ceilings: dict[common.Sport, float] = {}
    eased = horizon.load_factor(current, monday) < 1.0
    if pattern == "load" and not eased:
        slack = ctx.rules.weekly_hours_tolerance
        for sport, (low, high) in _targets(ctx).items():
            floors[sport] = low
            ceilings[sport] = high + slack / 2
    run_hours = {m: t.hours["run"] for m, t in totals.items()}
    planned = horizon.planning_targets(current)
    for week, target in planned.items():
        run_hours.setdefault(week, target.hours_by_sport.get("run", 0.0))
    base = rule_checks.run_baseline(
        run_hours,
        monday,
        min(run_hours) if run_hours else monday,
        ctx.athlete.current_fitness.weekly_hours.get("run", 0.0),
    )
    if base > 0:
        cap = base * (1 + ctx.rules.run_increase_max_pct / 100.0)
        ceilings["run"] = min(ceilings.get("run", cap), cap)
        if "run" in floors:
            floors["run"] = min(floors["run"], ceilings["run"])
    return floors, ceilings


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
            if horizon.disrupted(current, week):
                return None
            return totals[week].tss
        week = dates.add_days(week, -7)
    return None
