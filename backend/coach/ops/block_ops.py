"""Block-level operations."""

import datetime

from coach import dates, library
from coach.models import operations, plan
from coach.ops import common


def _build_block(
    draft: operations.BlockDraft, ctx: common.OpContext
) -> plan.Block:
    template = None
    if draft.template_id is not None:
        template = ctx.library.templates.get(draft.template_id)
        if template is None:
            known = ", ".join(sorted(ctx.library.templates))
            raise common.OpError(
                f"unknown template {draft.template_id!r} (known: {known})"
            )
    emphasis = draft.sport_emphasis
    if emphasis is None and template is not None:
        emphasis = template.sport_emphasis
    neutral = common.neutral_emphasis(ctx.athlete)
    full_emphasis = dict(neutral)
    if emphasis is not None:
        full_emphasis.update(emphasis)

    def pick[T](value: T | None, fallback: T) -> T:
        return value if value is not None else fallback

    weekly = draft.week_key_sessions
    if weekly is None and template is not None:
        if draft.week_pattern in (None, template.week_pattern):
            weekly = template.week_key_sessions
    return plan.Block(
        id=library.new_id("b"),
        name=draft.name,
        start=draft.start,
        end=draft.end,
        purpose=draft.purpose,
        sport_emphasis=full_emphasis,
        intensity_distribution=pick(
            draft.intensity_distribution,
            template.intensity_distribution if template else "custom",
        ),
        load_shape=pick(
            draft.load_shape, template.load_shape if template else "flat"
        ),
        week_pattern=pick(
            draft.week_pattern, template.week_pattern if template else None
        ),
        key_sessions=pick(
            draft.key_sessions, template.key_sessions if template else []
        ),
        template_id=draft.template_id,
        rationale=draft.rationale,
        key_session_specs=pick(
            draft.key_session_specs,
            template.key_session_specs if template else [],
        ),
        week_key_sessions=weekly,
    )


def _shrink_around(
    blocks: list[plan.Block], start: datetime.date, end: datetime.date
) -> list[plan.Block]:
    """Trims or removes blocks so nothing overlaps [start, end]."""
    out = []
    for block in blocks:
        if block.end < start or block.start > end:
            out.append(block)
        elif block.start < start:
            out.append(
                block.model_copy(update={"end": dates.add_days(start, -1)})
            )
        elif block.end > end:
            out.append(
                block.model_copy(update={"start": dates.add_days(end, 1)})
            )
    return out


def _shift_later(
    current: plan.Plan, start: datetime.date, days: int
) -> plan.Plan:
    """Moves everything on or after `start` later by `days`."""
    blocks = []
    for block in current.blocks:
        if block.start >= start:
            blocks.append(
                block.model_copy(
                    update={
                        "start": dates.add_days(block.start, days),
                        "end": dates.add_days(block.end, days),
                    }
                )
            )
        else:
            blocks.append(block)
    workouts = [
        w.model_copy(update={"date": dates.add_days(w.date, days)})
        if w.date >= start and not w.locked
        else w
        for w in current.workouts
    ]
    targets = [
        t.model_copy(update={"week_start": dates.add_days(t.week_start, days)})
        if t.week_start >= start
        else t
        for t in current.week_targets
    ]
    milestones = [
        m.model_copy(
            update={
                "week_start": dates.add_days(m.week_start, days),
                "day": dates.add_days(m.day, days) if m.day else None,
            }
        )
        if m.week_start >= start and m.race_name is None
        else m
        for m in current.milestones
    ]
    return current.model_copy(
        update={
            "blocks": blocks,
            "workouts": workouts,
            "week_targets": targets,
            "milestones": milestones,
        }
    )


def insert_block(
    current: plan.Plan, op: operations.InsertBlock, ctx: common.OpContext
) -> common.OpResult:
    """Adds a block over a date range; later blocks shift or shrink.

    Args:
        current: The plan.
        op: The operation.
        ctx: Profile, rules, library.

    Returns:
        The new plan, with the block's range marked for rebuilding.

    Raises:
        OpError: If the template is unknown.
    """
    block = _build_block(op.block, ctx)
    if op.overlap == "shift":
        length = (block.end - block.start).days + 1
        weeks = -(-length // 7)
        current = _shift_later(current, block.start, weeks * 7)
    blocks = _shrink_around(current.blocks, block.start, block.end)
    current = current.model_copy(update={"blocks": [*blocks, block]})
    current = common.without_workouts(current, block.start, block.end)
    return common.OpResult(
        plan=current.normalized(),
        dirty=(common.DirtyRange(block.start, block.end),),
    )


def update_block(
    current: plan.Plan, op: operations.UpdateBlock, ctx: common.OpContext
) -> common.OpResult:
    """Changes a block's attributes or rationale.

    Raises:
        OpError: If the block does not exist.
    """
    del ctx
    block = common.find_block(current, op.block_id)
    changes = op.changes.model_dump(exclude_none=True)
    if "sport_emphasis" in changes:
        merged = dict(block.sport_emphasis)
        merged.update(changes["sport_emphasis"])
        changes["sport_emphasis"] = merged
    updated = plan.Block.model_validate({**block.model_dump(), **changes})
    blocks = [updated if b.id == block.id else b for b in current.blocks]
    current = current.model_copy(update={"blocks": blocks})
    structural = set(changes) - {"name", "rationale", "key_sessions"}
    if not (op.regenerate and structural):
        return common.OpResult(plan=current.normalized())
    current = common.without_workouts(current, block.start, block.end)
    return common.OpResult(
        plan=current.normalized(),
        dirty=(common.DirtyRange(block.start, block.end),),
    )


def resize_block(
    current: plan.Plan, op: operations.ResizeBlock, ctx: common.OpContext
) -> common.OpResult:
    """Moves a block's start or end date.

    Dates the block gives up lose their workouts; dates it gains are
    marked for rebuilding. Neighbouring blocks shrink to make room.

    Raises:
        OpError: If the block does not exist or the dates are inverted.
    """
    del ctx
    block = common.find_block(current, op.block_id)
    start = op.start or block.start
    end = op.end or block.end
    if start > end:
        raise common.OpError("resize would put the start after the end")
    resized = block.model_copy(update={"start": start, "end": end})
    others = [b for b in current.blocks if b.id != block.id]
    blocks = [*_shrink_around(others, start, end), resized]
    current = current.model_copy(update={"blocks": blocks})
    dirty = []
    old = set(dates.daterange(block.start, block.end))
    new = set(dates.daterange(start, end))
    for day in sorted(old - new):
        current = common.without_workouts(current, day, day)
    gained = sorted(new - old)
    if gained:
        runs = [[gained[0], gained[0]]]
        for day in gained[1:]:
            if (day - runs[-1][1]).days == 1:
                runs[-1][1] = day
            else:
                runs.append([day, day])
        for first, last in runs:
            current = common.without_workouts(current, first, last)
            dirty.append(common.DirtyRange(first, last))
    return common.OpResult(plan=current.normalized(), dirty=tuple(dirty))


def delete_block(
    current: plan.Plan, op: operations.DeleteBlock, ctx: common.OpContext
) -> common.OpResult:
    """Removes a block and its workouts.

    Raises:
        OpError: If the block does not exist.
    """
    del ctx
    block = common.find_block(current, op.block_id)
    blocks = [b for b in current.blocks if b.id != block.id]
    milestones = [m for m in current.milestones if m.block_id != block.id]
    targets = [t for t in current.week_targets if t.block_id != block.id]
    current = current.model_copy(
        update={
            "blocks": blocks,
            "milestones": milestones,
            "week_targets": targets,
        }
    )
    current = common.without_workouts(current, block.start, block.end)
    return common.OpResult(plan=current.normalized())
