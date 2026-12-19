"""M2: the rule checker."""

import datetime

from coach.load import rules
from coach.models import plan, profile
from tests import conftest

D = datetime.date


def _find(violations, rule):
    return [v for v in violations if v.rule == rule]


def test_back_to_back_hard_days_report_a_violation(ctx, seed_plan):
    extra = conftest.make_workout(ctx, "run_vo2_5x3", D(2027, 1, 27))
    current = seed_plan.model_copy(
        update={"workouts": [*seed_plan.workouts, extra]}
    ).normalized()
    found = _find(
        rules.check(current, ctx.athlete, ctx.rules, ctx.season),
        rules.HARD_CONSECUTIVE,
    )
    assert len(found) == 1
    assert found[0].week_start == D(2027, 1, 25)
    assert "Tue-Wed" in found[0].message and "Wed-Thu" in found[0].message
    assert extra.id in found[0].workout_ids


def test_seed_plan_only_has_accepted_exceptions(ctx, seed_plan):
    assert rules.check(seed_plan, ctx.athlete, ctx.rules, ctx.season) == []
    raw = rules.find_violations(seed_plan, ctx.athlete, ctx.rules, ctx.season)
    assert {v.week_start for v in raw} == {D(2027, 1, 11)}


def test_exception_resurfaces_when_it_gets_worse(ctx, seed_plan):
    extra = conftest.make_workout(ctx, "run_vo2_5x3", D(2027, 1, 15))
    current = seed_plan.model_copy(
        update={"workouts": [*seed_plan.workouts, extra]}
    ).normalized()
    found = rules.check(current, ctx.athlete, ctx.rules, ctx.season)
    assert _find(found, rules.HARD_SESSIONS)


def test_too_many_hard_sessions_in_a_load_week(ctx):
    days = [D(2027, 1, 4 + i) for i in (0, 2, 4, 6)]
    workouts = [conftest.make_workout(ctx, "bike_vo2_5x4", d) for d in days]
    workouts.append(conftest.make_workout(ctx, "swim_css_10x100", days[0]))
    found = rules.find_violations(
        plan.Plan(workouts=workouts), ctx.athlete, ctx.rules
    )
    hard = _find(found, rules.HARD_SESSIONS)
    assert hard and hard[0].value == 5 and hard[0].limit == 4
    assert not _find(found, rules.HARD_CONSECUTIVE)


def test_run_volume_increase(ctx):
    days = [D(2027, 1, 4 + i) for i in range(7)]
    workouts = [
        conftest.make_workout(ctx, "run_easy", d, duration_min=60) for d in days
    ]
    found = rules.find_violations(
        plan.Plan(workouts=workouts), ctx.athlete, ctx.rules
    )
    ramp = _find(found, rules.RUN_RAMP)
    assert ramp and round(ramp[0].value) == 40


def test_sessions_per_day_and_recovery_day(ctx):
    workouts = []
    for i in range(7):
        day = D(2027, 1, 4 + i)
        workouts.append(conftest.make_workout(ctx, "bike_long_z2", day))
    day = D(2027, 1, 4)
    for library_id in ("run_easy", "swim_recovery", "strength_legs_a"):
        workouts.append(conftest.make_workout(ctx, library_id, day))
    found = rules.find_violations(
        plan.Plan(workouts=workouts), ctx.athlete, ctx.rules
    )
    assert _find(found, rules.SESSIONS_PER_DAY)
    assert _find(found, rules.RECOVERY_DAY)


def test_availability(ctx):
    limited = ctx.athlete.availability["swim"].model_copy(
        update={"days": ["mon"]}
    )
    athlete = ctx.athlete.model_copy(
        update={"availability": {**ctx.athlete.availability, "swim": limited}}
    )
    workout = conftest.make_workout(ctx, "swim_recovery", D(2027, 1, 5))
    found = rules.find_violations(
        plan.Plan(workouts=[workout]), athlete, ctx.rules
    )
    assert _find(found, rules.AVAILABILITY)


def test_lift_removes_a_rule_for_its_range(ctx, seed_plan):
    bare = seed_plan.model_copy(update={"exceptions": []})
    assert _find(rules.check(bare, ctx.athlete, ctx.rules), rules.HARD_SESSIONS)
    lifted = ctx.rules.model_copy(
        update={
            "lifts": [
                profile.RuleLift(
                    rule=rules.HARD_SESSIONS,
                    start=D(2027, 1, 11),
                    end=D(2027, 1, 17),
                    reason="test",
                )
            ]
        }
    )
    assert not _find(
        rules.check(bare, ctx.athlete, lifted), rules.HARD_SESSIONS
    )


def test_weekly_hours_and_down_week_rules(ctx, seed_plan):
    kept = [
        w
        for w in seed_plan.workouts
        if not (w.sport == "swim" and w.date >= D(2027, 2, 1))
    ]
    current = seed_plan.model_copy(update={"workouts": kept})
    found = rules.check(current, ctx.athlete, ctx.rules)
    hours = _find(found, rules.WEEKLY_HOURS)
    assert {v.week_start for v in hours} == {D(2027, 2, 1), D(2027, 2, 8)}
    doubled = [
        w.model_copy(update={"est_tss": w.est_tss * 1.6})
        if D(2027, 1, 18) <= w.date <= D(2027, 1, 24)
        else w
        for w in seed_plan.workouts
    ]
    current = seed_plan.model_copy(update={"workouts": doubled})
    assert _find(
        rules.check(current, ctx.athlete, ctx.rules), rules.DOWN_WEEK_TSS
    )
