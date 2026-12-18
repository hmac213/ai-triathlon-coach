"""M2: CTL, ATL, TSB and weekly totals."""

import datetime

import pytest

from coach.load import fitness
from tests import conftest

D = datetime.date


def test_step_load_formulas():
    ctl, atl = fitness.step_load(50.0, 50.0, 92.0)
    assert ctl == pytest.approx(51.0)
    assert atl == pytest.approx(56.0)


def test_daily_series_starts_on_monday_with_seed(ctx):
    workout = conftest.make_workout(ctx, "bike_endurance_z2", D(2027, 1, 6))
    load = fitness.daily_load([workout], seed_ctl=75.0)
    assert min(load) == D(2027, 1, 4)
    assert max(load) == D(2027, 1, 10)
    first = load[D(2027, 1, 4)]
    assert first.ctl == pytest.approx(75 - 75 / 42)
    assert first.tsb == pytest.approx(first.ctl - first.atl)


def test_weekly_totals(ctx):
    workouts = [
        conftest.make_workout(ctx, "bike_vo2_5x4", D(2027, 1, 5)),
        conftest.make_workout(ctx, "run_easy", D(2027, 1, 6)),
        conftest.make_workout(ctx, "run_long", D(2027, 1, 10)),
    ]
    week = fitness.weekly_totals(workouts, ctx.athlete)[D(2027, 1, 4)]
    assert week.hours["bike"] == pytest.approx(1.0)
    assert week.hours["run"] == pytest.approx(2.25)
    assert week.hard_sessions == 1
    assert week.tss == pytest.approx(sum(w.est_tss for w in workouts))
    assert week.ctl is not None and week.ctl_ramp is not None
    assert week.ctl_ramp == pytest.approx(week.ctl - 75)
