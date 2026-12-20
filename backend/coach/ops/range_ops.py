"""Operations over date ranges that cross week and block boundaries."""

from coach import dates, library
from coach.load import stress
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
            and not w.locked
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


def report_missed(
    current: plan.Plan, op: operations.ReportMissed, ctx: common.OpContext
) -> common.OpResult:
    """Records missed training and eases the following weeks back in.

    Workouts in the range are marked missed, so they stop counting
    toward load. The weeks after it get a load adjustment that steps
    from `ease_back_factor` up to normal, and are rebuilt.

    Raises:
        OpError: If the range is inverted.
    """
    del ctx
    if op.start > op.end:
        raise common.OpError("report_missed range start is after its end")
    workouts = [
        w.model_copy(update={"missed": True})
        if op.start <= w.date <= op.end and not w.locked
        else w
        for w in current.workouts
    ]
    first = dates.add_days(op.end, 1)
    adjustments = list(current.load_adjustments)
    weeks = dates.mondays_between(
        first, dates.add_days(first, 7 * op.ease_back_weeks - 1)
    )[: op.ease_back_weeks]
    for index, monday in enumerate(weeks):
        step = (1.0 - op.ease_back_factor) * index / op.ease_back_weeks
        adjustments.append(
            plan.LoadAdjustment(
                id=library.new_id("la"),
                start=max(monday, first),
                end=dates.add_days(monday, 6),
                factor=round(op.ease_back_factor + step, 2),
                reason=op.reason or op.rationale,
            )
        )
    current = current.model_copy(
        update={"workouts": workouts, "load_adjustments": adjustments}
    )
    if not weeks:
        return common.OpResult(plan=current.normalized())
    last = dates.add_days(weeks[-1], 6)
    current = common.without_workouts(current, first, last)
    horizon_end = dates.add_days(last, 7 * 8)
    return common.OpResult(
        plan=current.normalized(),
        dirty=(
            common.DirtyRange(first, last),
            common.DirtyRange(
                dates.add_days(last, 1), horizon_end, scope="targets"
            ),
        ),
    )


def set_thresholds(
    current: plan.Plan, op: operations.SetThresholds, ctx: common.OpContext
) -> common.OpResult:
    """Records new thresholds and recomputes upcoming sessions.

    Targets are stored relative to threshold, so the sessions keep
    their structure; durations of distance-based steps and the TSS
    that follows are recomputed. Locked and past sessions are left
    as they are.

    Raises:
        OpError: If no value is given.
    """
    old = current.thresholds or ctx.athlete.thresholds
    new = op.merged(old)
    if new == old:
        raise common.OpError("set_thresholds changes nothing")
    start = current.horizon_start
    workouts = [
        stress.finalize(w, new, ctx.rules)
        if not w.locked and (start is None or w.date >= start)
        else w
        for w in current.workouts
    ]
    current = current.model_copy(
        update={"workouts": workouts, "thresholds": new}
    )
    return common.OpResult(plan=current.normalized())
