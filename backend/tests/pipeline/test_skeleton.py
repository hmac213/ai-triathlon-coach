"""M3: the skeleton places sessions and sets weekly hours."""

import datetime

from coach.models import operations as ops
from coach.ops import block_ops
from coach.pipeline import skeleton

D = datetime.date


def _block_slots(ctx, plan_factory, **draft):
    base = dict(
        name="Even VO2",
        start=D(2027, 3, 1),
        end=D(2027, 3, 28),
        purpose="vo2",
        template_id="vo2_even",
        week_pattern=["load", "load", "down", "load"],
        rationale="why",
    )
    base.update(draft)
    op = ops.InsertBlock(block=ops.BlockDraft(**base), rationale="r")
    result = block_ops.insert_block(plan_factory, op, ctx)
    return result.plan, skeleton.build(result.plan, result.dirty, ctx)


def test_load_week_structure(ctx, seed_plan):
    _, slots = _block_slots(ctx, seed_plan)
    week = [s for s in slots if D(2027, 3, 1) <= s.date <= D(2027, 3, 7)]
    hard = sorted(s.date.weekday() for s in week if s.kind in ("vo2", "css"))
    assert len(hard) == 3
    assert all(b - a >= 2 for a, b in zip(hard, hard[1:], strict=False))
    assert sum(s.sport == "strength" for s in week) == 2
    assert {s.kind for s in week} >= {"long", "endurance", "vo2", "css"}
    per_day: dict[D, int] = {}
    for slot in week:
        per_day[slot.date] = per_day.get(slot.date, 0) + 1
    assert max(per_day.values()) <= ctx.athlete.max_sessions_per_day
    assert per_day[D(2027, 3, 1)] == 1


def test_hours_follow_profile_ranges(ctx, seed_plan):
    _, slots = _block_slots(ctx, seed_plan)
    week = [s for s in slots if D(2027, 3, 1) <= s.date <= D(2027, 3, 7)]
    for sport in ("bike", "run", "swim"):
        low, high = ctx.athlete.weekly_hours_target[sport]
        hours = (
            sum((s.target_duration_min or 0) for s in week if s.sport == sport)
            / 60
        )
        assert low - 0.15 <= hours <= high + 0.15, (sport, hours)


def test_down_week_is_lighter(ctx, seed_plan):
    _, slots = _block_slots(ctx, seed_plan)

    def minutes(start):
        end = start + datetime.timedelta(days=6)
        return sum(
            s.target_duration_min or 0 for s in slots if start <= s.date <= end
        )

    assert minutes(D(2027, 3, 15)) < 0.75 * minutes(D(2027, 3, 8))


def test_week_hours_respects_reweight(ctx, seed_plan):
    block = seed_plan.blocks[0]
    monday = D(2027, 1, 25)
    normal = skeleton.week_hours(seed_plan, block, monday, ctx.athlete)
    from coach.models import plan

    reweighted = seed_plan.model_copy(
        update={
            "reweights": [
                plan.Reweight(
                    id="rw",
                    start=monday,
                    end=D(2027, 1, 31),
                    sport_emphasis={"run": 0},
                )
            ]
        }
    )
    changed = skeleton.week_hours(reweighted, block, monday, ctx.athlete)
    assert changed["run"] == 0
    assert changed["bike"] == normal["bike"]


def test_c_race_replaces_a_key_session(ctx, seed_plan):
    _, slots = _block_slots(
        ctx,
        seed_plan,
        start=D(2027, 2, 15),
        end=D(2027, 2, 28),
        week_pattern=["load", "load"],
    )
    week = [s for s in slots if s.date <= D(2027, 2, 21)]
    race = [s for s in week if s.kind == "race"]
    assert len(race) == 1 and race[0].date == D(2027, 2, 21)
    assert not [s for s in week if s.sport == "run" and s.kind == "vo2"]
    assert not [s for s in week if s.sport == "run" and s.kind == "long"]
    assert [s.sport for s in week if s.date == D(2027, 2, 21)] == ["run"]
