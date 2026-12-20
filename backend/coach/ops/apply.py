"""Applies a list of operations to a copy of the plan."""

from collections.abc import Callable
from typing import Any

from coach.models import operations, plan, proposal
from coach.ops import (
    block_ops,
    common,
    milestone_ops,
    range_ops,
    workout_ops,
)

_HANDLERS: dict[str, Callable[[plan.Plan, Any, common.OpContext], Any]] = {
    "insert_block": block_ops.insert_block,
    "update_block": block_ops.update_block,
    "resize_block": block_ops.resize_block,
    "delete_block": block_ops.delete_block,
    "shift": workout_ops.shift,
    "swap": workout_ops.swap,
    "insert_workout": workout_ops.insert_workout,
    "delete_workout": workout_ops.delete_workout,
    "modify_workout": workout_ops.modify_workout,
    "reweight": range_ops.reweight,
    "add_emphasis": range_ops.add_emphasis,
    "regenerate": range_ops.regenerate,
    "add_milestone": milestone_ops.add_milestone,
    "update_milestone": milestone_ops.update_milestone,
    "move_milestone": milestone_ops.move_milestone,
    "delete_milestone": milestone_ops.delete_milestone,
    "lock_workout": workout_ops.lock_workout,
    "unlock_workout": workout_ops.unlock_workout,
    "report_missed": range_ops.report_missed,
    "set_thresholds": range_ops.set_thresholds,
}


def apply_one(
    current: plan.Plan, op: operations.Operation, ctx: common.OpContext
) -> common.OpResult:
    """Applies one operation.

    Raises:
        OpError: If the operation cannot be applied.
    """
    result: common.OpResult = _HANDLERS[op.op](current, op, ctx)
    return result


def apply_all(
    current: plan.Plan,
    ops: list[operations.Operation],
    ctx: common.OpContext,
) -> common.OpResult:
    """Applies operations in order. The input plan is never mutated.

    Args:
        current: The plan before the request.
        ops: Operations from the interpret step.
        ctx: Profile, rules, library.

    Returns:
        The combined result: final plan, dirty ranges, slots, and the
        ids of explicitly requested workouts.

    Raises:
        OpError: If any operation cannot be applied; the message names
            the operation.
    """
    dirty: list[common.DirtyRange] = []
    slots: list[proposal.Slot] = []
    explicit: list[str] = []
    for index, op in enumerate(ops):
        try:
            result = apply_one(current, op, ctx)
        except common.OpError as err:
            raise common.OpError(
                f"operation {index + 1} ({op.op}): {err}"
            ) from err
        current = result.plan
        dirty.extend(result.dirty)
        slots.extend(result.slots)
        explicit.extend(result.explicit_ids)
    return common.OpResult(
        plan=current,
        dirty=tuple(dirty),
        slots=tuple(slots),
        explicit_ids=tuple(explicit),
    )
