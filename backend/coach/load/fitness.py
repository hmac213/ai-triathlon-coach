"""Fitness (CTL), fatigue (ATL), form (TSB), and weekly totals."""

import collections
import dataclasses
import datetime

from coach import dates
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


def step_load(ctl: float, atl: float, tss: float) -> tuple[float, float]:
    """Advances CTL and ATL by one day with the day's TSS."""
    ctl = ctl + (tss - ctl) / CTL_DAYS
    atl = atl + (tss - atl) / ATL_DAYS
    return ctl, atl


def daily_tss(workouts: list[plan.Workout]) -> dict[datetime.date, float]:
    """Sums planned TSS per day."""
    out: dict[datetime.date, float] = collections.defaultdict(float)
    for workout in workouts:
        out[workout.date] += workout.est_tss
    return dict(out)


def daily_load(
    workouts: list[plan.Workout],
    seed_ctl: float,
    end: datetime.date | None = None,
) -> dict[datetime.date, DayLoad]:
    """Computes the daily CTL/ATL series over the planned workouts.

    The series starts on the Monday of the first planned workout, seeded
    with `seed_ctl` for both CTL and ATL, and runs to the Sunday of the
    last planned week (or `end` if later).

    Args:
        workouts: Finalized planned workouts.
        seed_ctl: Hand-seeded fitness at the start of the plan.
        end: Optional date to extend the series to.

    Returns:
        A map from date to the load state at the end of that day.
    """
    if not workouts:
        return {}
    per_day = daily_tss(workouts)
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
    workouts: list[plan.Workout], athlete: profile.AthleteProfile
) -> dict[datetime.date, WeekTotals]:
    """Computes hours per sport, TSS, hard sessions, CTL, TSB per week.

    Args:
        workouts: Finalized planned workouts.
        athlete: The profile, for the seed CTL.

    Returns:
        A map from week Monday to totals, for every week in the series.
    """
    load = daily_load(workouts, athlete.current_fitness.ctl)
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
    previous = athlete.current_fitness.ctl
    for monday in sorted(out):
        sunday = load[dates.add_days(monday, 6)]
        week = out[monday]
        week.ctl = sunday.ctl
        week.tsb = sunday.tsb
        week.ctl_ramp = sunday.ctl - previous
        previous = sunday.ctl
    return out
