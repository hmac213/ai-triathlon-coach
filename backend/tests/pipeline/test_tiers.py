"""M6, M8, M9: the pipeline in tiers, the weekly roll, and accept."""

import dataclasses
import datetime

import pytest

from coach import dates, horizon
from coach.load import rules as rule_checks
from coach.pipeline import runner
from tests import conftest

D = datetime.date
ANCHOR = D(2027, 1, 4)
LOCK = "Lock the Saturday group ride on Jan 23, 3 hours."
SICK = "I was sick and missed the last 10 days."
FTP = "My FTP is now 250 W."


def _week(current, monday):
    sunday = dates.add_days(monday, 6)
    return [w for w in current.workouts if monday <= w.date <= sunday]


def test_initial_plan_writes_two_weeks_then_targets(season_state):
    current = season_state.plan
    assert current.horizon_start == ANCHOR
    assert max(w.date for w in current.workouts) <= D(2027, 1, 17)
    assert len(_week(current, ANCHOR)) >= 8
    assert [t.week_start for t in current.week_targets] == (
        horizon.target_mondays(ANCHOR, horizon.Horizon())
    )
    assert len(current.blocks) == 9
    races = [m for m in current.milestones if m.race_name]
    assert len(races) == 4 and all(m.kind == "race" for m in races)


def test_initial_plan_lists_milestones_as_added(tiered, loaded):
    state = conftest.proposal.State(rules=loaded.rules)
    made = runner.run_request(conftest.SEASON, state, tiered, D(2026, 12, 28))
    assert {c.op for c in made.milestone_changes} == {"add"}
    assert not any(c.needs_check for c in made.milestone_changes)
    assert {w.tier for w in made.weeks} == {1, 2}
    assert len(made.weeks) == 6
    assert made.summary.count(". ") <= 2


def test_a_request_never_writes_sessions_beyond_tier_1(season_state, tiered):
    made = runner.run_request(FTP, season_state, tiered, D(2027, 1, 5))
    assert made.source == "profile_change"
    after = made.plan_after
    assert max(w.date for w in after.workouts) <= D(2027, 1, 17)
    assert after.thresholds.bike_ftp_w == 250
    changed = [
        s for w in made.weeks for s in w.sessions if s.status == "changed"
    ]
    assert changed and all(s.after.sport == "bike" for s in changed)
    assert all(s.before_steps != s.after_steps for s in changed)


def test_athlete_session_beyond_tier_1_becomes_a_lock(season_state, tiered):
    made = runner.run_request(LOCK, season_state, tiered, D(2026, 12, 28))
    after = made.plan_after
    beyond = [w for w in after.workouts if w.date > D(2027, 1, 17)]
    assert [(w.date, w.locked) for w in beyond] == [(D(2027, 1, 23), True)]
    week = next(w for w in made.weeks if w.week_start == D(2027, 1, 18))
    assert week.tier == 2
    assert week.target_before != week.target_after
    assert week.target_after.hours_by_sport["bike"] >= 3


def test_roll_promotes_one_week_and_keeps_the_rest(season_state, tiered):
    assert not runner.roll_due(
        season_state.plan, datetime.datetime(2027, 1, 10, 17, 59)
    )
    assert runner.roll_due(
        season_state.plan, datetime.datetime(2027, 1, 10, 18, 0)
    )
    made = runner.run_roll(season_state, tiered, D(2027, 1, 10))
    assert made.source == "weekly_roll" and made.status == "pending"
    after = made.plan_after
    assert after.horizon_start == D(2027, 1, 11)
    week3 = D(2027, 1, 18)
    for monday in (ANCHOR, D(2027, 1, 11)):
        assert _week(after, monday) == _week(season_state.plan, monday)
    target = season_state.plan.target_for(week3)
    tss = sum(w.est_tss for w in _week(after, week3))
    assert abs(tss - target.tss_target) <= 0.1 * target.tss_target
    assert after.target_for(D(2027, 2, 15)) is not None
    assert after.milestones == season_state.plan.milestones
    assert [w.week_start for w in made.weeks] == [week3, D(2027, 2, 15)]
    assert "Jan 11" in made.summary

    state, patch = runner.accept(season_state, made, deps=tiered)
    assert patch.source == "weekly_roll"
    again = runner.run_roll(state, tiered, D(2027, 1, 10))
    assert again.status == "answer" and "Already rolled" in again.reply
    assert not runner.roll_due(state.plan, datetime.datetime(2027, 1, 12, 9))
    assert runner.roll_due(state.plan, datetime.datetime(2027, 1, 17, 18))


def test_roll_stops_at_the_end_of_the_plan(season_state, tiered):
    late = runner.run_roll(season_state, tiered, D(2027, 10, 20))
    assert late.status == "answer" and "Oct 17" in late.reply
    assert not runner.roll_due(
        season_state.plan, datetime.datetime(2027, 10, 20, 9)
    )


def test_roll_catches_up_after_a_gap(season_state, tiered):
    made = runner.run_roll(season_state, tiered, D(2027, 2, 3))
    after = made.plan_after
    assert after.horizon_start == D(2027, 2, 1)
    assert _week(after, D(2027, 2, 1)) and _week(after, D(2027, 2, 8))
    # Only what is left of the current week is written.
    assert min(w.date for w in _week(after, D(2027, 2, 1))) >= D(2027, 2, 3)
    assert not _week(after, D(2027, 1, 25))


def test_week_that_misses_its_target_is_a_violation(season_state, tiered):
    made = runner.run_roll(season_state, tiered, D(2027, 1, 10))
    after = made.plan_after
    week3 = D(2027, 1, 18)
    kept = [w for w in after.workouts if w.date < week3 or w.sport == "swim"]
    thin = after.model_copy(update={"workouts": kept}).normalized()
    found = rule_checks.find_violations(
        thin,
        tiered.athlete,
        season_state.rules,
        tiered.season,
        frozenset({week3}),
    )
    mismatch = [v for v in found if v.rule == rule_checks.WEEK_TARGET]
    assert mismatch and mismatch[0].week_start == week3
    assert not [
        v
        for v in rule_checks.find_violations(
            thin, tiered.athlete, season_state.rules, tiered.season
        )
        if v.rule == rule_checks.WEEK_TARGET
    ]


def test_missed_days_ease_back_and_suggest_a_milestone_change(
    season_state, tiered
):
    made = runner.run_request(SICK, season_state, tiered, D(2027, 1, 14))
    after = made.plan_after
    assert all(w.missed for w in after.workouts if w.date <= D(2027, 1, 13))
    coach = [c for c in made.milestone_changes if c.origin == "coach"]
    assert len(coach) == 1 and not coach[0].applied
    assert after.milestones == season_state.plan.milestones

    # The milestone is unreachable now; that FAIL needs a decision.
    assert made.has_fail
    with pytest.raises(ValueError, match="override"):
        runner.accept(season_state, made, deps=tiered)
    ticks = frozenset({coach[0].id})
    state, patch = runner.accept(season_state, made, "", ticks, tiered)
    resized = next(
        m for m in state.plan.milestones if m.id == coach[0].after.id
    )
    assert resized.targets.tss < coach[0].before.targets.tss
    assert state.plan.target_for(resized.week_start).tss_target == (
        resized.targets.tss
    )
    assert [c.id for c in patch.milestone_changes if c.origin == "coach"]

    forced, _ = runner.accept(season_state, made, "I feel fine.", deps=tiered)
    assert forced.plan.milestones == season_state.plan.milestones


def test_requested_milestone_change_needs_its_check_mark(season_state, tiered):
    late = dataclasses.replace(tiered)
    made = runner.run_request(
        "Make my peak week 22 hours.", season_state, late, D(2027, 1, 5)
    )
    asked = [c for c in made.milestone_changes if c.origin == "request"]
    assert len(asked) == 1 and asked[0].needs_check and asked[0].op == "update"
    with pytest.raises(ValueError, match="own approval"):
        runner.accept(season_state, made, "reason", deps=tiered)
    state, _ = runner.accept(
        season_state, made, "reason", frozenset({asked[0].id}), tiered
    )
    peak = next(m for m in state.plan.milestones if m.kind == "peak_week")
    assert sum(peak.targets.hours_by_sport.values()) == 22


def test_summary_is_clipped_to_three_sentences():
    text = "One. Two! Three? Four. Five."
    assert runner.clip_sentences(text) == "One. Two! Three?"
    assert runner.clip_sentences("Short") == "Short"


def test_a_season_of_weekly_rolls_never_fails(season_state, tiered):
    state, day = season_state, D(2027, 1, 10)
    rolls = 0
    while True:
        made = runner.run_roll(state, tiered, day)
        if made.status == "answer":
            break
        assert made.status == "pending", (day, made.rulings)
        assert all(w.week_start >= state.plan.horizon_start for w in made.weeks)
        state, _ = runner.accept(state, made, deps=tiered)
        day = dates.add_days(day, 7)
        rolls += 1
    assert rolls == 40 and "Oct 17" in made.reply
    # Every week of every block ended up with sessions.
    final = state.plan
    for monday in dates.mondays_between(ANCHOR, D(2027, 10, 11)):
        assert _week(final, monday), monday
    assert final.milestones == season_state.plan.milestones


def test_rolls_after_illness_stay_inside_the_rules(season_state, tiered):
    made = runner.run_request(SICK, season_state, tiered, D(2027, 1, 14))
    ticks = frozenset(c.id for c in made.milestone_changes)
    state, _ = runner.accept(season_state, made, "", ticks, tiered)
    eased = state.plan.target_for(D(2027, 1, 18))
    assert "Eased" in eased.rationale
    # A week of missed days is not what the down week is sized from.
    assert eased.tss_target > 400
    day = D(2027, 1, 17)
    for _ in range(4):
        rolled = runner.run_roll(state, tiered, day)
        assert rolled.status == "pending", (day, rolled.rulings)
        state, _ = runner.accept(state, rolled, deps=tiered)
        day = dates.add_days(day, 7)
