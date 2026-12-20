"""M7: locks no operation may touch, and milestone operations."""

import datetime

import pytest

from coach.models import operations as ops
from coach.models import plan
from coach.ops import apply, common, milestone_ops

D = datetime.date
DAY = D(2027, 1, 20)


@pytest.fixture()
def locked(ctx, seed_plan):
    """The seed plan with every workout on Jan 20 locked."""
    workouts = [
        w.model_copy(update={"locked": True}) if w.date == DAY else w
        for w in seed_plan.workouts
    ]
    current = seed_plan.model_copy(update={"workouts": workouts})
    assert [w for w in current.workouts if w.locked]
    return current


def _locks(current):
    # `block_id` is derived from the date, so it follows the blocks.
    return sorted(
        w.model_dump_json(exclude={"block_id"})
        for w in current.workouts
        if w.locked
    )


def _block(current):
    return current.blocks[0]


COACH_OPS = [
    lambda p: ops.Shift(
        start=D(2027, 1, 18), end=D(2027, 1, 24), days=2, rationale="r"
    ),
    lambda p: ops.Swap(date_a=DAY, date_b=D(2027, 1, 21), rationale="r"),
    lambda p: ops.DeleteWorkout(date=DAY, rationale="r"),
    lambda p: ops.ReweightOp(
        start=D(2027, 1, 18),
        end=D(2027, 1, 31),
        sport_emphasis={"bike": 0.5, "run": 0.0, "swim": 0.3, "strength": 0.2},
        rationale="r",
    ),
    lambda p: ops.AddEmphasis(
        start=D(2027, 1, 18),
        end=D(2027, 1, 31),
        sport="bike",
        kind="low_cadence",
        focus="low cadence",
        rationale="r",
    ),
    lambda p: ops.Regenerate(
        start=D(2027, 1, 18), end=D(2027, 1, 24), rationale="r"
    ),
    lambda p: ops.ResizeBlock(
        block_id=_block(p).id, end=D(2027, 1, 17), rationale="r"
    ),
    lambda p: ops.DeleteBlock(block_id=_block(p).id, rationale="r"),
    lambda p: ops.InsertBlock(
        block=ops.BlockDraft(
            name="Build",
            start=D(2027, 1, 18),
            end=D(2027, 2, 14),
            purpose="build",
            template_id="build",
            rationale="why",
        ),
        overlap="shift",
        rationale="r",
    ),
    lambda p: ops.ReportMissed(
        start=D(2027, 1, 25), end=D(2027, 1, 27), rationale="r"
    ),
]


@pytest.mark.parametrize("make", COACH_OPS)
def test_no_operation_touches_a_locked_workout(make, ctx, locked):
    before = _locks(locked)
    result = apply.apply_all(locked, [make(locked)], ctx)
    assert _locks(result.plan) == before


def test_editing_a_lock_by_id_is_refused(ctx, locked):
    target = next(w for w in locked.workouts if w.locked)
    edits = [
        ops.DeleteWorkout(workout_ids=[target.id], rationale="r"),
        ops.ModifyWorkout(workout_id=target.id, duration_min=45, rationale="r"),
        ops.ModifyWorkout(
            workout_id=target.id, date=D(2027, 1, 22), rationale="r"
        ),
    ]
    for op in edits:
        with pytest.raises(common.OpError, match="locked"):
            apply.apply_all(locked, [op], ctx)


def test_lock_then_unlock(ctx, seed_plan):
    target = seed_plan.workouts[5]
    lock = ops.LockWorkout(workout_id=target.id, rationale="r")
    made = apply.apply_all(seed_plan, [lock], ctx).plan
    assert next(w for w in made.workouts if w.id == target.id).locked
    unlock = ops.UnlockWorkout(workout_id=target.id, rationale="r")
    back = apply.apply_all(made, [unlock], ctx).plan
    assert back.workouts == seed_plan.workouts


def test_insert_can_create_a_lock(ctx, seed_plan):
    op = ops.InsertWorkout(
        date=D(2027, 1, 23),
        sport="bike",
        kind="long",
        library_id=next(
            i
            for i, w in ctx.library.workouts.items()
            if w.sport == "bike" and w.kind == "long"
        ),
        locked=True,
        rationale="group ride",
    )
    result = apply.apply_all(seed_plan, [op], ctx)
    made = next(w for w in result.plan.workouts if w.id in result.explicit_ids)
    assert made.locked
    assert any(r.scope == "targets" for r in result.dirty)


def _milestone(**kwargs):
    base = dict(
        kind="peak_week",
        title="Biggest VO2 week",
        week_start=D(2027, 2, 3),
        targets=plan.MilestoneTargets(tss=800),
        rationale="why",
    )
    base.update(kwargs)
    return ops.AddMilestone(milestone=ops.MilestoneDraft(**base), rationale="r")


def _added(ctx, current, **kwargs):
    made = apply.apply_all(current, [_milestone(**kwargs)], ctx).plan
    return made, made.milestones[-1]


def test_add_milestone_snaps_to_its_week_and_block(ctx, seed_plan):
    made, milestone = _added(ctx, seed_plan)
    assert milestone.week_start == D(2027, 2, 1)
    assert milestone.block_id == seed_plan.blocks[0].id
    assert seed_plan.milestones == []
    with pytest.raises(common.OpError, match="no block"):
        _added(ctx, seed_plan, week_start=D(2027, 6, 7))
    # A day decides the week.
    _, dated = _added(ctx, seed_plan, day=D(2027, 2, 10))
    assert dated.week_start == D(2027, 2, 8)


def test_update_milestone_merges_targets(ctx, seed_plan):
    made, milestone = _added(ctx, seed_plan)
    op = ops.UpdateMilestone(
        milestone_id=milestone.id,
        targets=plan.MilestoneTargets(
            hours_by_sport={"bike": 9, "run": 5, "swim": 3, "strength": 1}
        ),
        rationale="r",
    )
    result = apply.apply_all(made, [op], ctx)
    changed = result.plan.milestones[-1]
    assert sum(changed.targets.hours_by_sport.values()) == 18
    # The old TSS no longer describes the week.
    assert changed.targets.tss is None
    assert changed.title == milestone.title
    assert any(r.scope == "targets" for r in result.dirty)


def test_move_milestone_keeps_the_weekday(ctx, seed_plan):
    made, milestone = _added(
        ctx,
        seed_plan,
        kind="key_session",
        title="Long ride",
        week_start=D(2027, 1, 25),
        day=D(2027, 1, 30),
        targets=plan.MilestoneTargets(sport="bike", duration_min=180),
    )
    op = ops.MoveMilestone(
        milestone_id=milestone.id, week_start=D(2027, 2, 8), rationale="r"
    )
    moved = apply.apply_all(made, [op], ctx).plan.milestones[-1]
    assert moved.week_start == D(2027, 2, 8)
    assert moved.day == D(2027, 2, 13)


def test_delete_milestone_and_unknown_id(ctx, seed_plan):
    made, milestone = _added(ctx, seed_plan)
    op = ops.DeleteMilestone(milestone_id=milestone.id, rationale="r")
    assert apply.apply_all(made, [op], ctx).plan.milestones == []
    with pytest.raises(common.OpError):
        apply.apply_all(seed_plan, [op], ctx)


def test_races_become_milestones_that_follow_the_calendar(ctx, loaded):
    current = plan.Plan(
        blocks=[
            plan.Block(
                id="b_1",
                name="Year",
                start=D(2027, 1, 4),
                end=D(2027, 10, 17),
                purpose="base",
                sport_emphasis={
                    "bike": 0.4,
                    "run": 0.3,
                    "swim": 0.2,
                    "strength": 0.1,
                },
                intensity_distribution="pyramidal",
                load_shape="ramp",
                key_sessions=[],
                rationale="why",
            )
        ]
    )
    synced = milestone_ops.sync_races(current, loaded.season.races)
    names = {m.race_name for m in synced.milestones}
    assert names == {r.name for r in loaded.season.races}
    assert milestone_ops.sync_races(synced, loaded.season.races) == synced
    race = synced.milestones[0]
    for op in (
        ops.MoveMilestone(
            milestone_id=race.id, week_start=D(2027, 3, 1), rationale="r"
        ),
        ops.DeleteMilestone(milestone_id=race.id, rationale="r"),
    ):
        with pytest.raises(common.OpError, match="race calendar"):
            apply.apply_all(synced, [op], ctx)
