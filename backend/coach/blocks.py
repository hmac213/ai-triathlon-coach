"""Block week helpers: week index, week pattern, key sessions per week."""

import datetime

from coach import dates
from coach.models import common, plan, profile

_DEFAULT_PATTERN: tuple[common.WeekPattern, ...] = (
    "load",
    "load",
    "load",
    "down",
)
_HARD_KINDS = frozenset(
    {
        "vo2",
        "vo2_touch",
        "threshold",
        "sweet_spot",
        "test",
        "css",
        "speed",
        "race",
    }
)


def is_hard_kind(kind: str) -> bool:
    """Returns whether sessions of this kind are usually hard."""
    return kind in _HARD_KINDS


def week_index(block: plan.Block, day: datetime.date) -> int:
    """Returns the zero-based week of the block that `day` falls in."""
    start = dates.monday_of(block.start)
    return (dates.monday_of(day) - start).days // 7


def week_count(block: plan.Block) -> int:
    """Returns how many calendar weeks the block touches."""
    return week_index(block, block.end) + 1


def pattern_for(block: plan.Block | None, index: int) -> common.WeekPattern:
    """Returns the pattern of a block week, cycling a short pattern."""
    if block is None:
        return "load"
    pattern = block.week_pattern or list(_DEFAULT_PATTERN)
    return pattern[index % len(pattern)]


def pattern_on(
    current: plan.Plan, monday: datetime.date
) -> tuple[plan.Block | None, common.WeekPattern]:
    """Returns the block and pattern governing the week of `monday`."""
    block = current.block_for(monday) or current.block_for(
        dates.add_days(monday, 6)
    )
    if block is None:
        return None, "load"
    return block, pattern_for(block, week_index(block, monday))


def sessions_for_week(
    block: plan.Block,
    index: int,
    standing: list[common.KeySessionSpec],
    pattern: common.WeekPattern | None = None,
) -> list[common.KeySessionSpec]:
    """Returns the key sessions for one block week.

    Explicit per-week sessions win. Otherwise load weeks get the block
    defaults, down weeks keep one short hard session, and test weeks
    test each sport. Standing sessions from the profile are added for
    any sport and kind the week does not already cover.

    Args:
        block: The block.
        index: Zero-based week of the block.
        standing: The profile's standing weekly sessions.
        pattern: Treat the week as this pattern instead of the
            block's own, e.g. "down" while easing back from illness.

    Returns:
        The key session specs for the week, in placement order.
    """
    forced = pattern is not None
    pattern = pattern or pattern_for(block, index)
    weekly = block.week_key_sessions
    if not forced and weekly is not None and index < len(weekly):
        specs = list(weekly[index])
    elif pattern == "load":
        specs = list(block.key_session_specs)
    elif pattern == "down":
        hard = [s for s in block.key_session_specs if is_hard_kind(s.kind)]
        specs = [s.model_copy(update={"count": 1}) for s in hard[:1]]
    elif pattern == "test":
        specs = [
            common.KeySessionSpec(sport="bike", kind="test"),
            common.KeySessionSpec(sport="run", kind="test"),
            common.KeySessionSpec(sport="swim", kind="test"),
        ]
    else:
        specs = []
    for extra in standing:
        if extra.sport == "strength":
            covered = any(s.sport == "strength" for s in specs)
        else:
            covered = any(
                s.sport == extra.sport and is_hard_kind(s.kind) for s in specs
            )
        if not covered:
            specs.append(extra)
    return specs


def requested_hard_sessions(
    block: plan.Block, index: int, athlete: profile.AthleteProfile
) -> int:
    """Returns how many hard sessions the block design asks of a week."""
    specs = sessions_for_week(block, index, athlete.standing_sessions)
    return sum(s.count for s in specs if is_hard_kind(s.kind))
