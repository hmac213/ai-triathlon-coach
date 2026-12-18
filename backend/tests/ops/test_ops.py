"""M4: every edit operation is a pure function with a unit test."""

import datetime

import pytest

from coach.models import operations as ops
from coach.ops import apply, block_ops, common, range_ops, workout_ops
from tests import conftest

D = datetime.date


def _draft(**kwargs):
    base = dict(
        name="Build",
        start=D(2027, 2, 15),
        end=D(2027, 3, 14),
        purpose="build",
        template_id="build",
        rationale="why",
    )
    base.update(kwargs)
    return ops.BlockDraft(**base)


def _on(current, day):
    return [w for w in current.workouts if w.date == day]


def test_operations_do_not_mutate_the_input(ctx, seed_plan):
    snapshot = seed_plan.model_dump_json()
    op = ops.Shift(
        start=D(2027, 1, 19), end=D(2027, 1, 23), days=-1, rationale="r"
    )
    workout_ops.shift(seed_plan, op, ctx)
    assert seed_plan.model_dump_json() == snapshot


def test_insert_block_fills_from_template(ctx, seed_plan):
    op = ops.InsertBlock(block=_draft(), rationale="r")
    result = block_ops.insert_block(seed_plan, op, ctx)
    block = result.plan.blocks[-1]
    assert block.template_id == "build"
    assert block.load_shape == "ramp"
    assert block.week_pattern == ["load", "load", "down"]
    assert abs(sum(block.sport_emphasis.values()) - 1) < 0.01
    assert result.dirty == (common.DirtyRange(D(2027, 2, 15), D(2027, 3, 14)),)


def test_insert_block_shrinks_overlapping_blocks(ctx, seed_plan):
    draft = _draft(start=D(2027, 2, 1), end=D(2027, 2, 28))
    result = block_ops.insert_block(
        seed_plan, ops.InsertBlock(block=draft, rationale="r"), ctx
    )
    vo2, new = result.plan.blocks
    assert vo2.end == D(2027, 1, 31)
    assert new.start == D(2027, 2, 1)
    assert not [w for w in result.plan.workouts if w.date >= D(2027, 2, 1)]


def test_insert_block_shift_moves_later_blocks(ctx, seed_plan):
    draft = _draft(start=D(2027, 1, 4), end=D(2027, 1, 17))
    op = ops.InsertBlock(block=draft, overlap="shift", rationale="r")
    result = block_ops.insert_block(seed_plan, op, ctx)
    new, vo2 = result.plan.blocks
    assert (new.start, new.end) == (D(2027, 1, 4), D(2027, 1, 17))
    assert (vo2.start, vo2.end) == (D(2027, 1, 18), D(2027, 2, 28))
    assert len(result.plan.workouts) == len(seed_plan.workouts)
    assert min(w.date for w in result.plan.workouts) == D(2027, 1, 18)


def test_insert_block_off_template(ctx, seed_plan):
    draft = _draft(template_id=None, purpose="custom")
    result = block_ops.insert_block(
        seed_plan, ops.InsertBlock(block=draft, rationale="r"), ctx
    )
    assert result.plan.blocks[-1].template_id is None


def test_insert_block_unknown_template(ctx, seed_plan):
    op = ops.InsertBlock(block=_draft(template_id="nope"), rationale="r")
    with pytest.raises(common.OpError):
        block_ops.insert_block(seed_plan, op, ctx)


def test_update_block(ctx, seed_plan):
    block = seed_plan.blocks[0]
    op = ops.UpdateBlock(
        block_id=block.id,
        changes=ops.BlockChanges(rationale="new why"),
        rationale="r",
    )
    result = block_ops.update_block(seed_plan, op, ctx)
    assert result.plan.blocks[0].rationale == "new why"
    assert not result.dirty
    assert len(result.plan.workouts) == len(seed_plan.workouts)
    op = ops.UpdateBlock(
        block_id=block.id,
        changes=ops.BlockChanges(load_shape="flat"),
        rationale="r",
    )
    result = block_ops.update_block(seed_plan, op, ctx)
    assert result.dirty and not result.plan.workouts


def test_resize_block(ctx, seed_plan):
    block = seed_plan.blocks[0]
    op = ops.ResizeBlock(block_id=block.id, end=D(2027, 2, 21), rationale="r")
    result = block_ops.resize_block(seed_plan, op, ctx)
    assert result.plan.blocks[0].end == D(2027, 2, 21)
    assert result.dirty == (common.DirtyRange(D(2027, 2, 15), D(2027, 2, 21)),)
    op = ops.ResizeBlock(block_id=block.id, end=D(2027, 2, 7), rationale="r")
    result = block_ops.resize_block(seed_plan, op, ctx)
    assert max(w.date for w in result.plan.workouts) == D(2027, 2, 7)


def test_delete_block(ctx, seed_plan):
    op = ops.DeleteBlock(block_id=seed_plan.blocks[0].id, rationale="r")
    result = block_ops.delete_block(seed_plan, op, ctx)
    assert not result.plan.blocks and not result.plan.workouts
    with pytest.raises(common.OpError):
        block_ops.delete_block(result.plan, op, ctx)


def test_shift(ctx, seed_plan):
    op = ops.Shift(
        start=D(2027, 1, 19), end=D(2027, 1, 23), days=-1, rationale="r"
    )
    result = workout_ops.shift(seed_plan, op, ctx)
    before = {w.id: w.date for w in seed_plan.workouts}
    for workout in result.plan.workouts:
        moved = D(2027, 1, 19) <= before[workout.id] <= D(2027, 1, 23)
        delta = (workout.date - before[workout.id]).days
        assert delta == (-1 if moved else 0)
    assert not _on(result.plan, D(2027, 1, 23))


def test_swap(ctx, seed_plan):
    a, b = D(2027, 1, 26), D(2027, 1, 28)
    op = ops.Swap(date_a=a, date_b=b, rationale="r")
    result = workout_ops.swap(seed_plan, op, ctx)
    assert {w.id for w in _on(result.plan, a)} == {
        w.id for w in _on(seed_plan, b)
    }
    assert {w.id for w in _on(result.plan, b)} == {
        w.id for w in _on(seed_plan, a)
    }


def test_insert_workout_from_library_steps_or_kind(ctx, seed_plan):
    day = D(2027, 1, 29)
    op = ops.InsertWorkout(
        date=day, sport="run", library_id="run_vo2_5x3", rationale="r"
    )
    result = workout_ops.insert_workout(seed_plan, op, ctx)
    added = [w for w in _on(result.plan, day) if w.id in result.explicit_ids]
    assert added[0].intensity == "hard" and added[0].est_tss > 0
    assert added[0].block_id == seed_plan.blocks[0].id

    op = ops.InsertWorkout(date=day, sport="bike", kind="vo2", rationale="r")
    result = workout_ops.insert_workout(seed_plan, op, ctx)
    assert len(result.slots) == 1 and result.slots[0].kind == "vo2"
    assert result.plan is seed_plan

    op = ops.InsertWorkout(
        date=day, sport="bike", library_id="run_easy", rationale="r"
    )
    with pytest.raises(common.OpError):
        workout_ops.insert_workout(seed_plan, op, ctx)


def test_delete_workout(ctx, seed_plan):
    day = D(2027, 1, 26)
    op = ops.DeleteWorkout(date=day, sport="run", rationale="r")
    result = workout_ops.delete_workout(seed_plan, op, ctx)
    assert not [w for w in _on(result.plan, day) if w.sport == "run"]
    assert [w for w in _on(result.plan, day) if w.sport == "bike"]
    target = seed_plan.workouts[0]
    op = ops.DeleteWorkout(workout_ids=[target.id], rationale="r")
    result = workout_ops.delete_workout(seed_plan, op, ctx)
    assert target.id not in {w.id for w in result.plan.workouts}
    with pytest.raises(common.OpError):
        workout_ops.delete_workout(
            seed_plan, ops.DeleteWorkout(rationale="r"), ctx
        )


def test_modify_workout(ctx, seed_plan):
    target = next(w for w in seed_plan.workouts if w.kind == "long")
    op = ops.ModifyWorkout(
        workout_id=target.id, duration_min=150, title="Longer", rationale="r"
    )
    result = workout_ops.modify_workout(seed_plan, op, ctx)
    changed = common.find_workout(result.plan, target.id)
    assert changed.title == "Longer"
    assert changed.est_duration_min == 150
    assert changed.est_tss > target.est_tss


def test_reweight_to_zero_removes_only_that_sport(ctx, seed_plan):
    op = ops.ReweightOp(
        start=D(2027, 1, 25),
        end=D(2027, 2, 14),
        sport_emphasis={"run": 0},
        rationale="r",
    )
    result = range_ops.reweight(seed_plan, op, ctx)
    late = [w for w in result.plan.workouts if w.date >= D(2027, 1, 25)]
    assert late and not [w for w in late if w.sport == "run"]
    assert not result.dirty
    removed = len(seed_plan.workouts) - len(result.plan.workouts)
    assert removed == sum(
        w.sport == "run" and w.date >= D(2027, 1, 25)
        for w in seed_plan.workouts
    )


def test_reweight_up_marks_sport_dirty(ctx, seed_plan):
    op = ops.ReweightOp(
        start=D(2027, 1, 25),
        end=D(2027, 1, 31),
        sport_emphasis={"swim": 0.25},
        rationale="r",
    )
    result = range_ops.reweight(seed_plan, op, ctx)
    assert result.dirty[0].sports == ("swim",)


def test_add_emphasis_converts_easy_sessions(ctx, seed_plan):
    op = ops.AddEmphasis(
        start=D(2027, 1, 25),
        end=D(2027, 2, 14),
        sport="bike",
        kind="low_cadence",
        focus="strength",
        sessions_per_week=2,
        rationale="r",
    )
    result = range_ops.add_emphasis(seed_plan, op, ctx)
    assert len(result.slots) == 6
    assert len(result.plan.workouts) == len(seed_plan.workouts) - 6
    assert all(s.kind == "low_cadence" for s in result.slots)
    kept = {w.id for w in result.plan.workouts}
    assert all(w.id in kept for w in seed_plan.workouts if w.kind == "vo2")


def test_regenerate(ctx, seed_plan):
    op = ops.Regenerate(
        start=D(2027, 2, 1), end=D(2027, 2, 7), sports=["swim"], rationale="r"
    )
    result = range_ops.regenerate(seed_plan, op, ctx)
    week = [
        w
        for w in result.plan.workouts
        if D(2027, 2, 1) <= w.date <= D(2027, 2, 7)
    ]
    assert week and not [w for w in week if w.sport == "swim"]


def test_apply_all_names_the_failing_operation(ctx, seed_plan):
    bad = ops.DeleteBlock(block_id="b_missing", rationale="r")
    good = ops.Swap(date_a=D(2027, 1, 26), date_b=D(2027, 1, 28), rationale="r")
    with pytest.raises(common.OpError, match="operation 2"):
        apply.apply_all(seed_plan, [good, bad], ctx)


def test_make_workout_helper(ctx):
    workout = conftest.make_workout(ctx, "bike_ftp_test", D(2027, 1, 5))
    assert workout.kind == "test" and workout.intensity == "hard"
