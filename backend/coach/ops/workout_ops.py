"""Single-workout operations and date moves."""

from coach import dates, library
from coach.load import stress
from coach.models import operations, plan, proposal
from coach.ops import common


def shift(
    current: plan.Plan, op: operations.Shift, ctx: common.OpContext
) -> common.OpResult:
    """Moves all workouts in a date range by N days.

    Raises:
        OpError: If the range is inverted.
    """
    del ctx
    if op.start > op.end:
        raise common.OpError("shift range start is after its end")
    workouts = [
        w.model_copy(update={"date": dates.add_days(w.date, op.days)})
        if op.start <= w.date <= op.end
        else w
        for w in current.workouts
    ]
    current = current.model_copy(update={"workouts": workouts})
    return common.OpResult(plan=current.normalized())


def swap(
    current: plan.Plan, op: operations.Swap, ctx: common.OpContext
) -> common.OpResult:
    """Swaps the workouts on two dates."""
    del ctx
    mapping = {op.date_a: op.date_b, op.date_b: op.date_a}
    workouts = [
        w.model_copy(update={"date": mapping[w.date]})
        if w.date in mapping
        else w
        for w in current.workouts
    ]
    current = current.model_copy(update={"workouts": workouts})
    return common.OpResult(plan=current.normalized())


def insert_workout(
    current: plan.Plan,
    op: operations.InsertWorkout,
    ctx: common.OpContext,
) -> common.OpResult:
    """Adds one workout from steps, a library id, or a kind.

    With steps or a library id the workout is built here. With only a
    kind, a slot is emitted for the fill step to write.

    Raises:
        OpError: If the library id is unknown or the sport mismatches.
    """
    workout_id = library.new_id("w")
    if op.steps is None and op.library_id is None:
        slot = proposal.Slot(
            id=workout_id,
            date=op.date,
            sport=op.sport,
            kind=op.kind,
            is_key_session=op.is_key_session,
            target_duration_min=op.duration_min,
            note=op.rationale,
        )
        return common.OpResult(
            plan=current, slots=(slot,), explicit_ids=(workout_id,)
        )
    if op.steps is not None:
        workout = plan.Workout(
            id=workout_id,
            date=op.date,
            sport=op.sport,
            title=op.title or f"{op.sport.capitalize()} {op.kind}",
            purpose=op.purpose or op.rationale,
            description=op.description or op.rationale,
            is_key_session=op.is_key_session,
            steps=op.steps,
            kind=op.kind,
        )
        workout = stress.finalize(workout, ctx.athlete.thresholds, ctx.rules)
    else:
        source = ctx.library.workouts.get(op.library_id or "")
        if source is None:
            raise common.OpError(f"unknown library id {op.library_id!r}")
        if source.sport != op.sport:
            raise common.OpError(
                f"{source.id} is a {source.sport} workout, not {op.sport}"
            )
        workout = library.instantiate(
            source,
            op.date,
            ctx.athlete,
            ctx.rules,
            duration_min=op.duration_min,
            is_key_session=op.is_key_session,
            workout_id=workout_id,
        )
        overrides = {
            "title": op.title,
            "purpose": op.purpose,
            "description": op.description,
        }
        workout = workout.model_copy(
            update={k: v for k, v in overrides.items() if v}
        )
    current = current.model_copy(
        update={"workouts": [*current.workouts, workout]}
    )
    return common.OpResult(
        plan=current.normalized(), explicit_ids=(workout_id,)
    )


def delete_workout(
    current: plan.Plan,
    op: operations.DeleteWorkout,
    ctx: common.OpContext,
) -> common.OpResult:
    """Removes workouts by id, or everything on a date (and sport).

    Raises:
        OpError: If nothing is named, or an id does not exist.
    """
    del ctx
    if not op.workout_ids and op.date is None:
        raise common.OpError("delete_workout needs workout ids or a date")
    for workout_id in op.workout_ids:
        common.find_workout(current, workout_id)

    def doomed(workout: plan.Workout) -> bool:
        if workout.id in op.workout_ids:
            return True
        if op.date is None or workout.date != op.date:
            return False
        return op.sport is None or workout.sport == op.sport

    kept = [w for w in current.workouts if not doomed(w)]
    current = current.model_copy(update={"workouts": kept})
    return common.OpResult(plan=current.normalized())


def modify_workout(
    current: plan.Plan,
    op: operations.ModifyWorkout,
    ctx: common.OpContext,
) -> common.OpResult:
    """Changes one workout; absent fields stay as they are.

    Raises:
        OpError: If the workout or library id does not exist.
    """
    workout = common.find_workout(current, op.workout_id)
    if op.library_id is not None:
        source = ctx.library.workouts.get(op.library_id)
        if source is None:
            raise common.OpError(f"unknown library id {op.library_id!r}")
        workout = library.instantiate(
            source,
            workout.date,
            ctx.athlete,
            ctx.rules,
            is_key_session=workout.is_key_session,
            workout_id=workout.id,
        )
    update: dict[str, object] = {}
    if op.steps is not None:
        update.update(steps=op.steps, library_id=None, flex_step=None)
    for field in ("date", "title", "purpose", "description"):
        value = getattr(op, field)
        if value is not None:
            update[field] = value
    workout = workout.model_copy(update=update)
    if op.duration_min is not None:
        workout = library.rescale(
            workout, op.duration_min, ctx.athlete, ctx.rules
        )
    workout = stress.finalize(workout, ctx.athlete.thresholds, ctx.rules)
    workouts = [workout if w.id == workout.id else w for w in current.workouts]
    current = current.model_copy(update={"workouts": workouts})
    return common.OpResult(
        plan=current.normalized(), explicit_ids=(workout.id,)
    )
