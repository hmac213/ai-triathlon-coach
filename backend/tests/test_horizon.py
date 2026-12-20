"""M6: the three tiers, and converting a v1.0 plan to them."""

import datetime

from coach import dates, horizon
from coach.models import plan

D = datetime.date
ANCHOR = D(2027, 1, 4)
HZ = horizon.Horizon()


def test_tiers_count_from_the_horizon_start():
    tiers = [
        horizon.tier(dates.add_days(ANCHOR, 7 * i), ANCHOR, HZ)
        for i in range(-1, 8)
    ]
    assert tiers == [1, 1, 1, 2, 2, 2, 2, 3, 3]
    assert horizon.detail_end(ANCHOR, HZ) == D(2027, 1, 17)
    assert horizon.target_mondays(ANCHOR, HZ) == [
        D(2027, 1, 18),
        D(2027, 1, 25),
        D(2027, 2, 1),
        D(2027, 2, 8),
    ]


def test_anchor_is_stored_start_else_this_week_or_first_block(seed_plan):
    assert horizon.anchor_for(plan.Plan(), D(2027, 3, 3)) == D(2027, 3, 1)
    assert horizon.anchor_for(seed_plan, D(2026, 12, 28)) == ANCHOR
    assert horizon.anchor_for(seed_plan, D(2027, 1, 20)) == D(2027, 1, 18)
    stored = seed_plan.model_copy(update={"horizon_start": ANCHOR})
    assert horizon.anchor_for(stored, D(2027, 1, 20)) == ANCHOR


def test_convert_keeps_sessions_only_in_tier_1_and_locks(seed_plan, loaded):
    far = next(w for w in seed_plan.workouts if w.date >= D(2027, 2, 1))
    workouts = [
        w.model_copy(update={"locked": True}) if w.id == far.id else w
        for w in seed_plan.workouts
    ]
    source = seed_plan.model_copy(update={"workouts": workouts})
    tiered = horizon.convert(source, ANCHOR, HZ, loaded.season)

    assert tiered.horizon_start == ANCHOR
    beyond = [w for w in tiered.workouts if w.date > D(2027, 1, 17)]
    assert [w.id for w in beyond] == [far.id]
    kept = [w for w in source.workouts if w.date <= D(2027, 1, 17)]
    assert [w.id for w in tiered.workouts if w.date <= D(2027, 1, 17)] == [
        w.id for w in kept
    ]


def test_convert_turns_tier_2_weeks_into_targets(seed_plan, loaded):
    tiered = horizon.convert(seed_plan, ANCHOR, HZ, loaded.season)
    assert [t.week_start for t in tiered.week_targets] == (
        horizon.target_mondays(ANCHOR, HZ)
    )
    for target in tiered.week_targets:
        sunday = dates.add_days(target.week_start, 6)
        week = [
            w
            for w in seed_plan.workouts
            if target.week_start <= w.date <= sunday
        ]
        assert target.tss_target == round(sum(w.est_tss for w in week))
        assert 1 <= len(target.key_sessions) <= 3
        assert sum(target.hours_by_sport.values()) > 5
    down = tiered.target_for(D(2027, 1, 18))
    assert down is not None and down.week_type == "down"
    # Tier 3 holds neither sessions nor targets.
    assert tiered.target_for(D(2027, 2, 15)) is None


def test_planning_targets_skip_weeks_that_have_sessions(seed_plan, loaded):
    tiered = horizon.convert(seed_plan, ANCHOR, HZ, loaded.season)
    assert set(horizon.planning_targets(tiered)) == set(
        horizon.target_mondays(ANCHOR, HZ)
    )
    written = seed_plan.model_copy(update={"week_targets": tiered.week_targets})
    assert horizon.planning_targets(written) == {}
