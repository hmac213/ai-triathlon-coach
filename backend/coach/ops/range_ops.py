"""Operations over date ranges that cross week and block boundaries."""

from coach import dates, library
from coach.models import operations, plan, proposal
from coach.ops import common

_CONVERTIBLE = ("endurance", "recovery", "long")


def reweight(
    current: plan.Plan, op: operations.ReweightOp, ctx: common.OpContext
) -> common.OpResult:
    """Changes sport emphasis over any date range, across blocks.

    A weight of 0 removes that sport's workouts for the exact range.
    Other sports are rebuilt for every week the range touches.

    Raises:
        OpError: If the range is inverted or no sport is named.
    """
    del ctx
    if op.start > op.end:
        raise common.OpError("reweight range start is after its end")
    if not op.sport_emphasis:
        raise common.OpError("reweight needs at least one sport")
    record = plan.Reweight(
        id=library.new_id("rw"),
        start=op.start,
        end=op.end,
        sport_emphasis=op.sport_emphasis,
    )
    current = current.model_copy(
        update={"reweights": [*current.reweights, record]}
    )
    removed = tuple(s for s, w in op.sport_emphasis.items() if w <= 0)
    rebuilt = tuple(s for s, w in op.sport_emphasis.items() if w > 0)
    if removed:
        current = common.without_workouts(current, op.start, op.end, removed)
    dirty = []
    if rebuilt:
        current = common.without_workouts(current, op.start, op.end, rebuilt)
        dirty.append(common.DirtyRange(op.start, op.end, rebuilt))
    return common.OpResult(plan=current.normalized(), dirty=tuple(dirty))


def add_emphasis(
    current: plan.Plan, op: operations.AddEmphasis, ctx: common.OpContext
) -> common.OpResult:
    """Adds a focus over a date range by converting easy sessions.

    In each week of the range, up to `sessions_per_week` easy sessions
    of the sport become slots of the requested kind, keeping their date
    and duration. Key sessions and hard sessions are left alone, so the
    week's structure and load stay close to what they were.

    Raises:
        OpError: If the range is inverted or the kind is not in the
            library for that sport.
    """
    if op.start > op.end:
        raise common.OpError("add_emphasis range start is after its end")
    if not ctx.library.of_kind(op.sport, op.kind):
        raise common.OpError(
            f"no {op.sport} library workout of kind {op.kind!r}"
        )
    record = plan.Emphasis(
        id=library.new_id("em"),
        start=op.start,
        end=op.end,
        sport=op.sport,
        kind=op.kind,
        focus=op.focus,
        sessions_per_week=op.sessions_per_week,
    )
    slots = []
    converted = set()
    for monday in dates.mondays_between(op.start, op.end):
        sunday = dates.add_days(monday, 6)
        candidates = [
            w
            for w in current.workouts
            if monday <= w.date <= sunday
            and op.start <= w.date <= op.end
            and w.sport == op.sport
            and w.kind in _CONVERTIBLE
            and not w.is_key_session
        ]
        candidates.sort(
            key=lambda w: (_CONVERTIBLE.index(w.kind), w.date, w.id)
        )
        for workout in candidates[: op.sessions_per_week]:
            converted.add(workout.id)
            slots.append(
                proposal.Slot(
                    id=library.new_id("w"),
                    date=workout.date,
                    sport=op.sport,
                    kind=op.kind,
                    target_duration_min=workout.est_duration_min,
                    note=op.focus,
                )
            )
    kept = [w for w in current.workouts if w.id not in converted]
    current = current.model_copy(
        update={
            "workouts": kept,
            "emphases": [*current.emphases, record],
        }
    )
    return common.OpResult(plan=current.normalized(), slots=tuple(slots))


def regenerate(
    current: plan.Plan, op: operations.Regenerate, ctx: common.OpContext
) -> common.OpResult:
    """Refills a date range from its block attributes.

    Raises:
        OpError: If the range is inverted.
    """
    del ctx
    if op.start > op.end:
        raise common.OpError("regenerate range start is after its end")
    sports = tuple(op.sports) if op.sports else None
    current = common.without_workouts(current, op.start, op.end, sports)
    return common.OpResult(
        plan=current.normalized(),
        dirty=(common.DirtyRange(op.start, op.end, sports),),
    )
