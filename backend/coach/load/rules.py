"""The hard-rule checker.

Code detects violations; it never fails a plan. Each violation becomes
a concern the critic must rule on.
"""

import collections
import datetime

from coach import blocks, dates, horizon
from coach.load import fitness, reach
from coach.models import common, plan, profile, proposal

CTL_RAMP = "ctl_ramp"
RUN_RAMP = "run_volume_increase"
HARD_CONSECUTIVE = "hard_consecutive_days"
HARD_SESSIONS = "hard_sessions_per_week"
RECOVERY_DAY = "recovery_day"
DOWN_WEEK_SPACING = "down_week_spacing"
DOWN_WEEK_TSS = "down_week_tss"
SESSIONS_PER_DAY = "sessions_per_day"
AVAILABILITY = "availability"
WEEKLY_HOURS = "weekly_hours"
RACE_WEEK = "race_week"
WEEK_TARGET = "week_target_mismatch"
MILESTONE_UNREACHABLE = "milestone_unreachable"
_TARGET_TOLERANCE = 0.10


def _violation(
    rule: str,
    monday: datetime.date,
    value: float,
    limit: float,
    excess: float,
    message: str,
    suffix: str = "",
    days: list[datetime.date] | None = None,
    workout_ids: list[str] | None = None,
) -> proposal.Violation:
    key = f"{rule}:{monday.isoformat()}{suffix}"
    return proposal.Violation(
        id=key,
        rule=rule,
        key=key,
        week_start=monday,
        dates=days or [],
        workout_ids=workout_ids or [],
        value=round(value, 2),
        limit=limit,
        excess=round(excess, 3),
        message=message,
    )


def _week_label(monday: datetime.date) -> str:
    return f"week of {monday.strftime('%b')} {monday.day}"


def is_easy_day(
    workouts: list[plan.Workout], rules: profile.RuleConfig
) -> bool:
    """Returns whether a day's workouts make it a rest or easy day."""
    if any(w.intensity == "hard" or w.kind == "long" for w in workouts):
        return False
    return sum(w.est_tss for w in workouts) <= rules.easy_day_max_tss


def run_baseline(
    run_hours: dict[datetime.date, float],
    monday: datetime.date,
    first_week: datetime.date,
    seeded: float,
) -> float:
    """Returns the run-volume baseline: the peak of the prior 3 weeks.

    Weeks before the plan starts count as the profile's seeded hours.
    """
    prior = []
    for back in (1, 2, 3):
        week = dates.add_days(monday, -7 * back)
        if week < first_week:
            prior.append(seeded)
        else:
            prior.append(run_hours.get(week, 0.0))
    return max(prior)


def find_violations(
    current: plan.Plan,
    athlete: profile.AthleteProfile,
    rules: profile.RuleConfig,
    season: profile.Season | None = None,
    promoted: frozenset[datetime.date] = frozenset(),
) -> list[proposal.Violation]:
    """Runs every hard rule over the plan.

    Args:
        current: A normalized plan with finalized workouts.
        athlete: The athlete profile.
        rules: Rule limits.
        season: The season, for race-week rules.
        promoted: Mondays of weeks whose sessions were just written
            from a week target; these are checked against the target.

    Returns:
        Every violation, before lifts and accepted exceptions.
    """
    workouts = [w for w in current.workouts if not w.missed]
    targets = horizon.planning_targets(current)
    totals = fitness.weekly_totals(workouts, athlete, targets)
    out: list[proposal.Violation] = []
    out.extend(_milestone_violations(current, totals, athlete, rules))
    unreachable = {v.week_start for v in out}
    out.extend(_target_violations(current, totals, promoted))
    if not totals:
        return out
    by_day: dict[datetime.date, list[plan.Workout]] = collections.defaultdict(
        list
    )
    for workout in workouts:
        by_day[workout.date].append(workout)
    first_week = min(totals)
    run_hours = {m: t.hours["run"] for m, t in totals.items()}
    seeded_run = athlete.current_fitness.weekly_hours.get("run", 0.0)
    races = season.races if season else []
    streak = 0
    last_load_tss: float | None = None

    for monday in sorted(totals):
        week = totals[monday]
        days = dates.week_dates(monday)
        week_workouts = [w for d in days for w in by_day.get(d, [])]
        block, pattern = blocks.pattern_on(current, monday)
        if monday in targets:
            ramp = week.ctl_ramp or 0.0
            limit = rules.ctl_ramp_max_per_week
            # An unreachable milestone week is already reported, with
            # better numbers, by the milestone check.
            if (
                pattern == "load"
                and ramp > limit + 0.05
                and monday not in unreachable
            ):
                out.append(
                    _violation(
                        CTL_RAMP,
                        monday,
                        ramp,
                        limit,
                        ramp - limit,
                        f"CTL ramp {ramp:.1f}/week from the week target, "
                        f"limit {limit:g}, {_week_label(monday)}.",
                    )
                )
            streak = 0 if pattern in ("down", "race") else streak + 1
            out.extend(_spacing(monday, streak, rules))
            if pattern == "load":
                last_load_tss = week.tss
            continue
        if not week_workouts:
            streak = 0
            last_load_tss = None
            continue
        full = block is None or (
            block.start <= monday and block.end >= days[-1]
        )
        label = _week_label(monday)
        race = next((r for r in races if r.date in days), None)
        is_down = pattern in ("down", "race")

        ramp = week.ctl_ramp or 0.0
        limit = rules.ctl_ramp_max_per_week
        if pattern == "load" and ramp > limit + 0.05:
            out.append(
                _violation(
                    CTL_RAMP,
                    monday,
                    ramp,
                    limit,
                    ramp - limit,
                    f"CTL ramp {ramp:.1f}/week, limit {limit:g}, {label}.",
                )
            )

        hours = week.hours["run"]
        base = run_baseline(run_hours, monday, first_week, seeded_run)
        allowed = base * (1 + rules.run_increase_max_pct / 100.0)
        if hours > allowed + 0.05 and hours > 1.0:
            pct = (hours / base - 1) * 100 if base > 0 else 100.0
            out.append(
                _violation(
                    RUN_RAMP,
                    monday,
                    pct,
                    rules.run_increase_max_pct,
                    hours - allowed,
                    f"Run volume {hours:.1f} h, up {pct:.0f}% on the "
                    f"recent peak of {base:.1f} h, limit "
                    f"{rules.run_increase_max_pct:g}%, {label}.",
                )
            )

        hard_days = [
            d
            for d in days
            if any(w.intensity == "hard" for w in by_day.get(d, []))
        ]
        pairs = [
            d
            for d in hard_days
            if any(
                w.intensity == "hard"
                for w in by_day.get(dates.add_days(d, 1), [])
            )
        ]
        if pairs:
            involved = sorted(
                {p for d in pairs for p in (d, dates.add_days(d, 1))}
            )
            names = ", ".join(
                f"{d.strftime('%a')}-{dates.add_days(d, 1).strftime('%a')}"
                for d in pairs
            )
            out.append(
                _violation(
                    HARD_CONSECUTIVE,
                    monday,
                    len(pairs),
                    0,
                    len(pairs),
                    f"Hard sessions on consecutive days ({names}), {label}.",
                    days=involved,
                    workout_ids=[
                        w.id
                        for d in involved
                        for w in by_day.get(d, [])
                        if w.intensity == "hard"
                    ],
                )
            )

        hard_limit = (
            rules.max_hard_sessions_down_week
            if is_down
            else rules.max_hard_sessions_load_week
        )
        if week.hard_sessions > hard_limit:
            out.append(
                _violation(
                    HARD_SESSIONS,
                    monday,
                    week.hard_sessions,
                    hard_limit,
                    week.hard_sessions - hard_limit,
                    f"{week.hard_sessions} hard sessions, limit "
                    f"{hard_limit} in a {pattern} week, {label}.",
                    workout_ids=[
                        w.id for w in week_workouts if w.intensity == "hard"
                    ],
                )
            )

        active_days = [d for d in days if by_day.get(d)]
        if len(active_days) >= 5 and not any(
            is_easy_day(by_day.get(d, []), rules) for d in days
        ):
            out.append(
                _violation(
                    RECOVERY_DAY,
                    monday,
                    0,
                    1,
                    1,
                    f"No rest or easy day, {label}.",
                )
            )

        if is_down:
            streak = 0
        else:
            streak += 1
            out.extend(_spacing(monday, streak, rules))

        if full and last_load_tss and (pattern == "down" or race):
            ratio = week.tss / last_load_tss
            rule = None
            if race and race.priority == "B":
                rule, (low, high) = RACE_WEEK, rules.b_race_tss_range
                what = f"B-race week ({race.name})"
            elif pattern == "down" and not race:
                rule, (low, high) = DOWN_WEEK_TSS, rules.down_week_tss_range
                what = "Down week"
            if rule and not low - 0.02 <= ratio <= high + 0.02:
                excess = max(low - ratio, ratio - high)
                out.append(
                    _violation(
                        rule,
                        monday,
                        ratio * 100,
                        high * 100,
                        excess,
                        f"{what} at {ratio * 100:.0f}% of the previous "
                        f"load week's TSS, target {low * 100:.0f}-"
                        f"{high * 100:.0f}%, {label}.",
                    )
                )
        if pattern == "load":
            # A load week with missed days is no reference for the
            # down week after it.
            missed_days = horizon.disrupted(current, monday)
            last_load_tss = None if missed_days else week.tss

        counts = {d: len(by_day.get(d, [])) for d in days}
        most = max(counts.values())
        if most > athlete.max_sessions_per_day:
            over = [d for d in days if counts[d] > athlete.max_sessions_per_day]
            out.append(
                _violation(
                    SESSIONS_PER_DAY,
                    monday,
                    most,
                    athlete.max_sessions_per_day,
                    sum(counts[d] - athlete.max_sessions_per_day for d in over),
                    f"{most} sessions on "
                    f"{', '.join(d.strftime('%a') for d in over)}, limit "
                    f"{athlete.max_sessions_per_day} per day, {label}.",
                    days=over,
                )
            )

        blocked = [
            w
            for w in week_workouts
            if dates.weekday_name(w.date)
            not in athlete.availability[w.sport].days
        ]
        if blocked:
            out.append(
                _violation(
                    AVAILABILITY,
                    monday,
                    len(blocked),
                    0,
                    len(blocked),
                    f"{len(blocked)} session(s) on days marked "
                    f"unavailable for that sport, {label}.",
                    days=sorted({w.date for w in blocked}),
                    workout_ids=[w.id for w in blocked],
                )
            )

        # Hour targets describe a normal load week, not one with
        # missed days or an ease-back after them.
        eased = horizon.load_factor(current, monday) < 1.0 or any(
            w.missed and w.date in days for w in current.workouts
        )
        if pattern == "load" and full and block is not None and not eased:
            for sport, (low, high) in athlete.weekly_hours_target.items():
                out.extend(
                    _hours_violation(
                        monday, sport, week.hours[sport], low, high, rules
                    )
                )
    out.extend(_outline_spacing(current, max(totals), streak, rules))
    return out


def _outline_spacing(
    current: plan.Plan,
    last: datetime.date,
    streak: int,
    rules: profile.RuleConfig,
) -> list[proposal.Violation]:
    """Checks down-week spacing in the weeks that are only outlined.

    Weeks past the last session or target have no load to check, but
    their blocks already say which weeks are down weeks.
    """
    out: list[proposal.Violation] = []
    if not current.blocks:
        return out
    end = max(b.end for b in current.blocks)
    monday = dates.add_days(last, 7)
    while monday <= end:
        block, pattern = blocks.pattern_on(current, monday)
        if block is None or pattern in ("down", "race"):
            streak = 0
        else:
            streak += 1
            out.extend(_spacing(monday, streak, rules))
        monday = dates.add_days(monday, 7)
    return out


def _spacing(
    monday: datetime.date, streak: int, rules: profile.RuleConfig
) -> list[proposal.Violation]:
    """Reports the week that makes a run of load weeks one too long."""
    limit = rules.max_weeks_between_down_weeks
    if streak != limit + 1:
        return []
    return [
        _violation(
            DOWN_WEEK_SPACING,
            monday,
            streak,
            limit,
            1,
            f"{streak} weeks in a row without a down week, limit "
            f"{limit}, {_week_label(monday)}.",
        )
    ]


def _hours_violation(
    monday: datetime.date,
    sport: common.Sport,
    hours: float,
    low: float,
    high: float,
    rules: profile.RuleConfig,
) -> list[proposal.Violation]:
    tolerance = rules.weekly_hours_tolerance
    if low - tolerance <= hours <= high + tolerance:
        return []
    excess = max(low - hours, hours - high)
    return [
        _violation(
            WEEKLY_HOURS,
            monday,
            hours,
            high if hours > high else low,
            excess,
            f"{sport.capitalize()} {hours:.1f} h, target {low:g}-"
            f"{high:g} h in load weeks, {_week_label(monday)}.",
            suffix=f":{sport}",
        )
    ]


def _target_violations(
    current: plan.Plan,
    totals: dict[datetime.date, fitness.WeekTotals],
    promoted: frozenset[datetime.date],
) -> list[proposal.Violation]:
    """Checks just-written weeks against the targets they came from."""
    out = []
    for monday in sorted(promoted):
        target = current.target_for(monday)
        week = totals.get(monday)
        if target is None or week is None or target.tss_target <= 0:
            continue
        label = _week_label(monday)
        share = week.tss / target.tss_target - 1.0
        if abs(share) > _TARGET_TOLERANCE + 0.005:
            out.append(
                _violation(
                    WEEK_TARGET,
                    monday,
                    week.tss,
                    target.tss_target,
                    abs(share) - _TARGET_TOLERANCE,
                    f"Sessions add up to {week.tss:.0f} TSS, "
                    f"{share * 100:+.0f}% against the week target of "
                    f"{target.tss_target}, allowed +/-10%, {label}.",
                    suffix=":tss",
                )
            )
        sunday = dates.add_days(monday, 6)
        have = {
            (w.sport, w.kind)
            for w in current.workouts
            if monday <= w.date <= sunday and not w.missed
        }
        missing = [
            k for k in target.key_sessions if (k.sport, k.kind) not in have
        ]
        if missing:
            names = ", ".join(k.title or f"{k.sport} {k.kind}" for k in missing)
            out.append(
                _violation(
                    WEEK_TARGET,
                    monday,
                    len(missing),
                    0,
                    len(missing),
                    f"The week target's key session(s) are missing: "
                    f"{names}, {label}.",
                    suffix=":key",
                )
            )
    return out


def _milestone_violations(
    current: plan.Plan,
    totals: dict[datetime.date, fitness.WeekTotals],
    athlete: profile.AthleteProfile,
    rules: profile.RuleConfig,
) -> list[proposal.Violation]:
    """Checks that every future whole-week milestone can be reached."""
    out = []
    start = current.horizon_start
    for milestone in current.milestones:
        if start is not None and milestone.week_start < start:
            continue
        found = reach.project(current, totals, milestone, athlete, rules)
        if found is None or found.reachable:
            continue
        need, most = found.required_tss, found.projected_tss
        hours = (
            f" ({found.required_hours:.1f} h)" if found.required_hours else ""
        )
        message = (
            f"{milestone.title} needs about {need:.0f} TSS{hours}. The "
            f"most the plan can reach by the "
            f"{_week_label(milestone.week_start)} inside the CTL ramp "
            f"limit of {rules.ctl_ramp_max_per_week:g}/week is about "
            f"{most:.0f} TSS (~{most / reach.TSS_PER_HOUR:.1f} h), from a "
            f"projected CTL of {found.ctl_before:.0f}."
        )
        key = f"{MILESTONE_UNREACHABLE}:{milestone.id}"
        out.append(
            proposal.Violation(
                id=key,
                rule=MILESTONE_UNREACHABLE,
                key=key,
                week_start=milestone.week_start,
                value=round(need),
                limit=round(most),
                excess=round((need - most) / most, 3),
                message=message,
            )
        )
    return out


def _lifted(
    violation: proposal.Violation, lifts: list[profile.RuleLift]
) -> bool:
    for lift in lifts:
        if lift.rule != violation.rule:
            continue
        after = lift.start is None or violation.week_start >= (
            dates.monday_of(lift.start)
        )
        before = lift.end is None or violation.week_start <= lift.end
        if after and before:
            return True
    return False


def check(
    current: plan.Plan,
    athlete: profile.AthleteProfile,
    rules: profile.RuleConfig,
    season: profile.Season | None = None,
    promoted: frozenset[datetime.date] = frozenset(),
) -> list[proposal.Violation]:
    """Returns the violations that still need a ruling.

    Lifted rules are skipped. A violation the athlete already accepted
    stays quiet unless it has become worse than what was accepted.

    Args:
        current: A normalized plan with finalized workouts.
        athlete: The athlete profile.
        rules: Rule limits and lifts.
        season: The season, for race-week rules.
        promoted: Mondays of weeks just written from a week target.

    Returns:
        Open violations, ordered by week.
    """
    accepted = {e.key: e.excess for e in current.exceptions}
    out = []
    found = find_violations(current, athlete, rules, season, promoted)
    for violation in found:
        if _lifted(violation, rules.lifts):
            continue
        prior = accepted.get(violation.key)
        if prior is not None and violation.excess <= prior + 1e-6:
            continue
        out.append(violation)
    return out
