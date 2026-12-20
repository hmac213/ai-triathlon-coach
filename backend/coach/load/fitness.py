"""Fitness (CTL), fatigue (ATL), form (TSB), and weekly totals."""

import collections
import dataclasses
import datetime

from coach import dates, horizon
from coach.models import common, plan, profile

CTL_DAYS = 42.0
ATL_DAYS = 7.0


@dataclasses.dataclass(frozen=True)
class DayLoad:
    """Load state at the end of one day."""

    date: datetime.date
    tss: float
    ctl: float
    atl: float

    @property
    def tsb(self) -> float:
        """Form: fitness minus fatigue."""
        return self.ctl - self.atl


@dataclasses.dataclass
class WeekTotals:
    """Totals for one Monday-Sunday week."""

    week_start: datetime.date
    hours: dict[common.Sport, float]
    tss: float
    hard_sessions: int
    ctl: float | None = None
    tsb: float | None = None
    ctl_ramp: float | None = None
    from_target: bool = False


def step_load(ctl: float, atl: float, tss: float) -> tuple[float, float]:
    """Advances CTL and ATL by one day with the day's TSS."""
    ctl = ctl + (tss - ctl) / CTL_DAYS
    atl = atl + (tss - atl) / ATL_DAYS
    return ctl, atl


def daily_tss(workouts: list[plan.Workout]) -> dict[datetime.date, float]:
    """Sums planned TSS per day."""
    out: dict[datetime.date, float] = collections.defaultdict(float)
    for workout in workouts:
        if not workout.missed:
            out[workout.date] += workout.est_tss
    return dict(out)


def daily_load(
    workouts: list[plan.Workout],
    seed_ctl: float,
    end: datetime.date | None = None,
    targets: dict[datetime.date, plan.WeekTarget] | None = None,
) -> dict[datetime.date, DayLoad]:
    """Computes the daily CTL/ATL series over the planned load.

    The series starts on the Monday of the first planned week, seeded
    with `seed_ctl` for both CTL and ATL, and runs to the Sunday of the
    last planned week (or `end` if later). A week target spreads its
    TSS evenly over the week, less any locked sessions already there.

    Args:
        workouts: Finalized planned workouts.
        seed_ctl: Hand-seeded fitness at the start of the plan.
        end: Optional date to extend the series to.
        targets: Week targets standing in for sessions, by Monday.

    Returns:
        A map from date to the load state at the end of that day.
    """
    per_day = collections.defaultdict(float, daily_tss(workouts))
    for monday, target in (targets or {}).items():
        week = dates.week_dates(monday)
        fixed = sum(per_day.get(d, 0.0) for d in week)
        spread = max(0.0, target.tss_target - fixed) / 7.0
        for day in week:
            per_day[day] += spread
    if not per_day:
        return {}
    start = dates.monday_of(min(per_day))
    last = dates.add_days(dates.monday_of(max(per_day)), 6)
    if end is not None and end > last:
        last = end
    ctl = atl = seed_ctl
    out = {}
    for day in dates.daterange(start, last):
        tss = per_day.get(day, 0.0)
        ctl, atl = step_load(ctl, atl, tss)
        out[day] = DayLoad(date=day, tss=tss, ctl=ctl, atl=atl)
    return out


def weekly_totals(
    workouts: list[plan.Workout],
    athlete: profile.AthleteProfile,
    targets: dict[datetime.date, plan.WeekTarget] | None = None,
) -> dict[datetime.date, WeekTotals]:
    """Computes hours per sport, TSS, hard sessions, CTL, TSB per week.

    Args:
        workouts: Finalized planned workouts.
        athlete: The profile, for the seed CTL.
        targets: Week targets standing in for sessions, by Monday. Such
            a week reports the target's hours and TSS.

    Returns:
        A map from week Monday to totals, for every week in the series.
    """
    targets = targets or {}
    workouts = [w for w in workouts if not w.missed]
    load = daily_load(workouts, athlete.current_fitness.ctl, targets=targets)
    out: dict[datetime.date, WeekTotals] = {}
    for day in load:
        monday = dates.monday_of(day)
        if monday not in out:
            out[monday] = WeekTotals(
                week_start=monday,
                hours={s: 0.0 for s in common.SPORTS},
                tss=0.0,
                hard_sessions=0,
            )
    for workout in workouts:
        week = out[dates.monday_of(workout.date)]
        week.hours[workout.sport] += workout.est_duration_min / 60.0
        week.tss += workout.est_tss
        if workout.intensity == "hard":
            week.hard_sessions += 1
    for monday, target in targets.items():
        week = out[monday]
        week.from_target = True
        week.tss = max(week.tss, float(target.tss_target))
        for sport in common.SPORTS:
            week.hours[sport] = max(
                week.hours[sport], target.hours_by_sport.get(sport, 0.0)
            )
    previous = athlete.current_fitness.ctl
    for monday in sorted(out):
        sunday = load[dates.add_days(monday, 6)]
        week = out[monday]
        week.ctl = sunday.ctl
        week.tsb = sunday.tsb
        week.ctl_ramp = sunday.ctl - previous
        previous = sunday.ctl
    return out


def plan_totals(
    current: plan.Plan, athlete: profile.AthleteProfile
) -> dict[datetime.date, WeekTotals]:
    """Weekly totals over the whole plan: sessions and week targets."""
    return weekly_totals(
        current.workouts, athlete, horizon.planning_targets(current)
    )


def week_gain() -> float:
    """Returns the share of a CTL gap that one week of load closes."""
    return 1.0 - (1.0 - 1.0 / CTL_DAYS) ** 7


def max_week_tss(ctl: float, ramp_limit: float) -> float:
    """Returns the weekly TSS that raises CTL by exactly `ramp_limit`."""
    return 7.0 * (ctl + ramp_limit / week_gain())
