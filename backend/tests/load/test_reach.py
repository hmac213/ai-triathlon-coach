"""M8: the ramp toward milestones, and whether they can be reached."""

import datetime

from coach import blocks, dates, horizon
from coach.load import fitness, reach
from coach.load import rules as rule_checks
from coach.models import operations as ops
from coach.models import plan
from coach.ops import apply
from coach.pipeline import targets as targets_step

D = datetime.date
ANCHOR = D(2027, 1, 4)
HZ = horizon.Horizon()
PEAK = D(2027, 2, 1)


def _with_peak(ctx, current, **targets):
    op = ops.AddMilestone(
        milestone=ops.MilestoneDraft(
            kind="peak_week",
            title="Peak",
            week_start=PEAK,
            targets=plan.MilestoneTargets(**targets),
            rationale="why",
        ),
        rationale="r",
    )
    return apply.apply_all(current, [op], ctx).plan


def _tiered(ctx, seed_plan, loaded, **targets):
    current = horizon.convert(seed_plan, ANCHOR, HZ, loaded.season)
    current = _with_peak(ctx, current, **targets)
    mondays = horizon.target_mondays(ANCHOR, HZ)
    drafts = targets_step.draft(current, mondays, ctx)
    current = targets_step.without_targets(current, mondays)
    return current.model_copy(update={"week_targets": drafts}).normalized()


def test_required_tss_comes_from_tss_or_hours():
    def make(**kwargs):
        return plan.Milestone(
            id="m_1",
            block_id="b_1",
            kind="peak_week",
            title="Peak",
            week_start=PEAK,
            rationale="why",
            **kwargs,
        )

    hours = {"bike": 8.0, "run": 5.0, "swim": 2.0, "strength": 1.0}
    assert (
        reach.required_tss(
            make(targets=plan.MilestoneTargets(tss=900, hours_by_sport=hours))
        )
        == 900
    )
    by_hours = reach.required_tss(
        make(targets=plan.MilestoneTargets(hours_by_sport=hours))
    )
    assert by_hours == 16 * reach.TSS_PER_HOUR
    assert reach.required_tss(make()) is None
    session = make(
        day=D(2027, 2, 6), targets=plan.MilestoneTargets(duration_min=240)
    )
    assert reach.required_tss(session) is None


def test_max_week_tss_sits_exactly_on_the_ramp_limit():
    tss = fitness.max_week_tss(75.0, 6.0)
    ctl = 75.0 + (tss / 7.0 - 75.0) * fitness.week_gain()
    assert abs(ctl - 81.0) < 0.3


def test_targets_ramp_to_the_milestone_with_a_down_week(ctx, seed_plan, loaded):
    current = _tiered(ctx, seed_plan, loaded, tss=800)
    by_week = {t.week_start: t for t in current.week_targets}
    assert by_week[PEAK].tss_target == 800
    assert "Peak" in by_week[PEAK].rationale

    totals = fitness.plan_totals(current, ctx.athlete)
    down = D(2027, 1, 18)
    assert blocks.pattern_on(current, down)[1] == "down"
    last_load = totals[D(2027, 1, 11)].tss
    share = by_week[down].tss_target / last_load
    assert 0.6 <= share <= 0.7

    # One step from the last load week toward the milestone, and no
    # further than the CTL ramp allows.
    step = by_week[D(2027, 1, 25)].tss_target
    assert min(last_load, 800) - 1 <= step <= max(last_load, 800) + 1
    ctl = totals[down].ctl
    limit = fitness.max_week_tss(ctl, ctx.rules.ctl_ramp_max_per_week)
    assert step <= limit + 1
    low, high = ctx.athlete.weekly_hours_target["bike"]
    assert low <= by_week[D(2027, 1, 25)].hours_by_sport["bike"] <= high
    assert len(by_week[down].key_sessions) <= 2
    assert all(len(t.key_sessions) <= 3 for t in current.week_targets)


def test_reachable_milestone_raises_nothing(ctx, seed_plan, loaded):
    current = _tiered(ctx, seed_plan, loaded, tss=800)
    found = rule_checks.find_violations(
        current, ctx.athlete, ctx.rules, loaded.season
    )
    assert not [v for v in found if v.rule == rule_checks.MILESTONE_UNREACHABLE]
    totals = fitness.plan_totals(current, ctx.athlete)
    numbers = reach.project(
        current, totals, current.milestones[0], ctx.athlete, ctx.rules
    )
    assert numbers is not None and numbers.reachable


def test_unreachable_milestone_is_reported_with_numbers(ctx, seed_plan, loaded):
    hours = {"bike": 12.0, "run": 6.0, "swim": 3.0, "strength": 1.0}
    current = _tiered(ctx, seed_plan, loaded, hours_by_sport=hours)
    found = [
        v
        for v in rule_checks.find_violations(
            current, ctx.athlete, ctx.rules, loaded.season
        )
        if v.rule == rule_checks.MILESTONE_UNREACHABLE
    ]
    assert len(found) == 1
    violation = found[0]
    assert violation.value == round(22 * reach.TSS_PER_HOUR)
    assert 0 < violation.limit < violation.value
    assert violation.week_start == PEAK
    assert f"{violation.value:.0f} TSS (22.0 h)" in violation.message
    assert f"{violation.limit:.0f} TSS" in violation.message
    # The same fact is not reported a second time as a CTL ramp.
    others = rule_checks.find_violations(
        current, ctx.athlete, ctx.rules, loaded.season
    )
    assert not [
        v
        for v in others
        if v.rule == rule_checks.CTL_RAMP and v.week_start == PEAK
    ]


def test_missed_workouts_carry_no_load(ctx, seed_plan):
    day = dates.add_days(ANCHOR, 1)
    missed = [
        w.model_copy(update={"missed": True}) if w.date <= day else w
        for w in seed_plan.workouts
    ]
    before = fitness.weekly_totals(seed_plan.workouts, ctx.athlete)
    after = fitness.weekly_totals(missed, ctx.athlete)
    assert after[ANCHOR].tss < before[ANCHOR].tss
