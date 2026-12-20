"""Runs one request through the whole pipeline and returns a proposal."""

import concurrent.futures
import dataclasses
import datetime
import hashlib
import re

from coach import dates, horizon, library
from coach import horizon as horizon_lib
from coach.llm import base
from coach.load import rules as rule_checks
from coach.models import operations, plan, profile, proposal
from coach.ops import apply as ops_apply
from coach.ops import common as ops_common
from coach.ops import milestone_ops
from coach.pipeline import diff as diff_step
from coach.pipeline import fill as fill_step
from coach.pipeline import fit as fit_step
from coach.pipeline import skeleton
from coach.pipeline import targets as targets_step

_SCHEMA_RETRIES = 3


@dataclasses.dataclass(frozen=True)
class Deps:
    """What the pipeline needs besides the request and the state."""

    athlete: profile.AthleteProfile
    season: profile.Season
    library: library.Library
    backend: base.Backend
    max_fill_retries: int = 3
    horizon: horizon_lib.Horizon = horizon_lib.Horizon()


def _fill_batch(
    request: str,
    current: plan.Plan,
    slots: list[proposal.Slot],
    feedback: tuple[str, ...],
    deps: Deps,
    ctx: ops_common.OpContext,
) -> list[plan.Workout]:
    """Fills one batch; a schema error goes straight back to fill."""
    notes = feedback
    errors: list[str] = []
    for _ in range(_SCHEMA_RETRIES):
        filled = deps.backend.fill(
            base.FillInput(
                request=request,
                athlete=deps.athlete,
                plan=current,
                slots=slots,
                library=deps.library,
                feedback=notes,
            )
        )
        workouts, errors = fill_step.build_workouts(slots, filled, ctx)
        if not errors:
            return workouts
        notes = feedback + tuple(f"Schema error: {e}" for e in errors)
    raise base.LlmError(
        "fill step kept returning invalid workouts: " + "; ".join(errors)
    )


def _fill(
    request: str,
    current: plan.Plan,
    slots: list[proposal.Slot],
    feedback: tuple[str, ...],
    deps: Deps,
    ctx: ops_common.OpContext,
) -> list[plan.Workout]:
    """Fills every slot, one LLM call per week, in parallel."""
    by_week: dict[datetime.date, list[proposal.Slot]] = {}
    for slot in slots:
        by_week.setdefault(dates.monday_of(slot.date), []).append(slot)
    batches = [by_week[m] for m in sorted(by_week)]
    if not batches:
        return []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = pool.map(
            lambda batch: _fill_batch(
                request, current, batch, feedback, deps, ctx
            ),
            batches,
        )
        return [w for batch in results for w in batch]


def _with_workouts(
    current: plan.Plan, workouts: list[plan.Workout]
) -> plan.Plan:
    replaced = {w.id for w in workouts}
    kept = [w for w in current.workouts if w.id not in replaced]
    return current.model_copy(
        update={"workouts": [*kept, *workouts]}
    ).normalized()


def _normalize_rulings(
    violations: list[proposal.Violation], result: proposal.CriticResult
) -> list[proposal.Ruling]:
    """Keeps one ruling per violation; a missing ruling counts as FAIL."""
    given = {r.violation_id: r for r in result.rulings}
    out = []
    for violation in violations:
        ruling = given.get(violation.id)
        if ruling is None:
            ruling = proposal.Ruling(
                violation_id=violation.id,
                ruling="FAIL",
                reason="The critic gave no ruling, which counts as FAIL.",
            )
        out.append(ruling)
    return out


def _refill_slots(
    current: plan.Plan,
    failed: list[proposal.Violation],
    new_ids: set[str],
    explicit: set[str],
) -> list[proposal.Slot]:
    """Turns the generated workouts of failed weeks back into slots."""
    weeks = {v.week_start for v in failed}
    return [
        proposal.Slot(
            id=w.id,
            date=w.date,
            sport=w.sport,
            kind=w.kind,
            is_key_session=w.is_key_session,
            target_duration_min=w.est_duration_min,
        )
        for w in current.workouts
        if dates.monday_of(w.date) in weeks
        and w.id in new_ids
        and w.id not in explicit
        and not w.locked
    ]


def _context(
    current: plan.Plan, rules: profile.RuleConfig, deps: Deps
) -> ops_common.OpContext:
    """Builds the operation context, with the plan's thresholds."""
    return ops_common.OpContext(
        athlete=horizon.effective_athlete(deps.athlete, current),
        rules=rules,
        library=deps.library,
        season=deps.season,
    )


def state_hash(state: proposal.State) -> str:
    """Returns a fingerprint of the state a proposal was built on."""
    return hashlib.sha256(state.model_dump_json().encode()).hexdigest()[:16]


def clip_sentences(text: str, limit: int = 3) -> str:
    """Returns at most `limit` sentences of `text`."""
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return " ".join(parts[:limit])


def _interpret(
    text: str, state: proposal.State, deps: Deps, today: datetime.date
) -> tuple[operations.InterpretResult, ops_common.OpResult]:
    """Interprets and applies; an apply error gets one more try."""
    ctx = _context(state.plan, state.rules, deps)
    error = ""
    for attempt in range(2):
        interpreted = deps.backend.interpret(
            base.InterpretInput(
                request=text,
                today=today,
                athlete=ctx.athlete,
                season=deps.season,
                rules=state.rules,
                plan=state.plan,
                library=deps.library,
                error=error,
                anchor=horizon.anchor_for(state.plan, today),
                horizon=deps.horizon,
            )
        )
        try:
            applied = ops_apply.apply_all(
                state.plan, interpreted.operations, ctx
            )
        except ops_common.OpError as err:
            if attempt == 1:
                raise
            error = str(err)
            continue
        return interpreted, applied
    raise AssertionError("unreachable")


def _in_block(current: plan.Plan, monday: datetime.date) -> bool:
    return current.block_in_week(monday) is not None


def _to_tiers(
    applied: ops_common.OpResult,
    anchor: datetime.date,
    hz: horizon.Horizon,
    today: datetime.date,
    promote: bool,
) -> tuple[
    plan.Plan,
    list[ops_common.DirtyRange],
    list[proposal.Slot],
    set[datetime.date],
    dict[datetime.date, plan.WeekTarget],
]:
    """Sorts what the operations left to rebuild into the three tiers.

    Tier 1 gets sessions, tier 2 gets week targets, tier 3 gets
    neither. Sessions beyond tier 1 are dropped unless locked; a
    session the athlete adds out there becomes a lock.

    Args:
        applied: The plan and dirty ranges after the operations.
        anchor: The horizon start.
        hz: Tier boundaries.
        today: The date of the request or roll.
        promote: Whether to write sessions for tier-1 weeks that hold
            none yet, and targets for tier-2 weeks that have none (the
            weekly roll).

    Returns:
        The plan, the date ranges that need sessions, the single slots
        to fill, the weeks that need a target, and the targets of the
        weeks being promoted to sessions.
    """
    current = applied.plan
    last = horizon.detail_end(anchor, hz)
    tier2 = horizon.target_mondays(anchor, hz)
    # A plan first made mid-season starts at its horizon: no sessions
    # are written for weeks that are already over.
    floor = anchor if current.horizon_start is None else None
    sessions: list[ops_common.DirtyRange] = []
    target_weeks: set[datetime.date] = set()
    for rng in applied.dirty:
        first = max(rng.start, floor) if floor else rng.start
        if rng.scope == "all" and first <= min(rng.end, last):
            sessions.append(
                ops_common.DirtyRange(first, min(rng.end, last), rng.sports)
            )
        for monday in tier2:
            if rng.start <= dates.add_days(monday, 6) and rng.end >= monday:
                target_weeks.add(monday)
    promoted: dict[datetime.date, plan.WeekTarget] = {}
    if promote:
        for index in range(hz.detail_weeks):
            monday = dates.add_days(anchor, 7 * index)
            sunday = dates.add_days(monday, 6)
            if sunday < today or horizon.has_sessions(current, monday):
                continue
            if not _in_block(current, monday):
                continue
            sessions.append(ops_common.DirtyRange(max(monday, today), sunday))
            target = current.target_for(monday)
            if target is not None and monday >= today:
                promoted[monday] = target
        for monday in tier2:
            if current.target_for(monday) is None:
                target_weeks.add(monday)

    explicit = set(applied.explicit_ids)
    workouts = []
    for workout in current.workouts:
        if workout.date <= last or workout.locked:
            workouts.append(workout)
        elif workout.id in explicit:
            workouts.append(workout.model_copy(update={"locked": True}))
    slots = [
        s.model_copy(update={"locked": True}) if s.date > last else s
        for s in applied.slots
    ]
    targets = [
        t
        for t in current.week_targets
        if t.week_start >= anchor and horizon.tier(t.week_start, anchor, hz) < 3
    ]
    current = current.model_copy(
        update={
            "workouts": workouts,
            "week_targets": targets,
            "horizon_start": anchor,
        }
    )
    target_weeks = {m for m in target_weeks if _in_block(current, m)}
    return current, sessions, slots, target_weeks, promoted


def _moved_targets(
    before: plan.Plan,
    current: plan.Plan,
    mondays: list[datetime.date],
    rules: profile.RuleConfig,
    deps: Deps,
) -> list[datetime.date]:
    """Narrows the weeks to rebuild to those whose numbers moved.

    A week keeps its target, words included, when code would draft the
    same week before and after the change. This keeps unrelated weeks
    out of the diff and out of the sketch step.
    """
    have = [m for m in mondays if before.target_for(m) is not None]
    if not have:
        return mondays
    old = targets_step.draft(before, have, _context(before, rules, deps))
    new = targets_step.draft(current, have, _context(current, rules, deps))

    def facts(drafts: list[plan.WeekTarget]) -> dict[datetime.date, str]:
        return {
            d.week_start: d.model_dump_json(exclude={"block_id"})
            for d in drafts
        }

    was, now = facts(old), facts(new)
    return [m for m in mondays if m not in was or was[m] != now.get(m)]


def _reasons(ops: list[operations.Operation]) -> dict[str, str]:
    """Maps milestone ids to the rationale of the operation on them."""
    out = {}
    for op in ops:
        milestone_id = getattr(op, "milestone_id", None)
        if milestone_id:
            out[milestone_id] = op.rationale
    return out


def _develop(
    result: proposal.Proposal,
    before: plan.Plan,
    applied: ops_common.OpResult,
    rules: profile.RuleConfig,
    deps: Deps,
    today: datetime.date,
    anchor: datetime.date,
    promote: bool = False,
) -> proposal.Proposal:
    """Takes an edited plan through the rest of the pipeline.

    Skeleton (code), fill (LLM), fit (code), week targets (code, then
    LLM), check (code), critique and rule (LLM), resolve (code).

    Args:
        result: The proposal so far: id, source, request, reply.
        before: The plan before the change.
        applied: The plan after the operations, with what to rebuild.
        rules: Rule configuration.
        deps: Profile, season, library, LLM backend, horizon.
        today: The date of the request or roll.
        anchor: The horizon start of the proposed plan.
        promote: Whether this is a roll, which writes sessions and
            targets for weeks that newly entered a tier.

    Returns:
        The finished proposal: pending or failed.
    """
    text = result.request
    hz = deps.horizon
    current, dirty, op_slots, target_weeks, promoted = _to_tiers(
        applied, anchor, hz, today, promote
    )
    current = milestone_ops.sync_races(current, deps.season.races)
    ctx = _context(current, rules, deps)
    slots = [
        *op_slots,
        *skeleton.build(current, tuple(dirty), ctx, promoted),
    ]
    explicit = set(applied.explicit_ids)
    workouts = _fill(text, current, slots, (), deps, ctx)
    new_ids = {w.id for w in workouts}
    current = _with_workouts(current, workouts)
    scalable = new_ids - explicit
    current = fit_step.fit(current, scalable, ctx, promoted).normalized()

    mondays = _moved_targets(before, current, sorted(target_weeks), rules, deps)
    if mondays:
        written = targets_step.build(text, current, mondays, ctx, deps.backend)
        current = targets_step.without_targets(current, mondays)
        current = current.model_copy(
            update={"week_targets": [*current.week_targets, *written]}
        ).normalized()

    checked = frozenset(promoted)
    attempts = 0
    while True:
        violations = rule_checks.check(
            current, ctx.athlete, rules, deps.season, checked
        )
        difference = diff_step.compute(before, current)
        critic = deps.backend.critique(
            base.CriticInput(
                request=text,
                today=today,
                athlete=ctx.athlete,
                season=deps.season,
                rules=rules,
                operations=result.operations,
                plan_before=before,
                plan_after=current,
                diff=difference,
                violations=violations,
                explicit_ids=tuple(explicit),
                source=result.source,
            )
        )
        rulings = _normalize_rulings(violations, critic)
        failed_ids = {r.violation_id for r in rulings if r.ruling == "FAIL"}
        failed = [v for v in violations if v.id in failed_ids]
        if not failed or attempts >= deps.max_fill_retries:
            break
        again = _refill_slots(current, failed, new_ids, explicit)
        if not again:
            break
        reasons = tuple(
            f"FAIL: {v.message} Critic: {r.reason}"
            for v in failed
            for r in rulings
            if r.violation_id == v.id
        )
        attempts += 1
        rewritten = _fill(text, current, again, reasons, deps, ctx)
        retried = _with_workouts(current, rewritten)
        retried = fit_step.fit(retried, scalable, ctx, promoted).normalized()
        if retried == current:
            break
        current = retried

    return result.model_copy(
        update={
            "status": "failed" if failed else "pending",
            "has_fail": bool(failed),
            "diff": difference,
            "weeks": diff_step.week_diffs(
                before, current, deps.athlete, anchor, hz, today
            ),
            "milestone_changes": diff_step.milestone_changes(
                before,
                current,
                _reasons(result.operations),
                critic.milestone_suggestions,
                violations,
            ),
            "violations": violations,
            "rulings": rulings,
            "notes": critic.notes,
            "critic_summary": critic.summary,
            "fill_attempts": attempts + 1,
            "plan_after": current,
        }
    )


def run_request(
    text: str,
    state: proposal.State,
    deps: Deps,
    today: datetime.date,
) -> proposal.Proposal:
    """Runs the pipeline for one request.

    Interpret (LLM), apply (code), then the shared steps: skeleton,
    fill, fit, week targets, check, critique and rule, resolve.

    Args:
        text: The athlete's request in plain language.
        state: Current plan and rule configuration. Not modified.
        deps: Profile, season, library, LLM backend, horizon.
        today: The date the request is made on.

    Returns:
        A proposal: pending, failed (a FAIL ruling survived every
        retry), or answer (the coach replied without proposing a change).

    Raises:
        LlmError: If the LLM backend cannot produce a usable answer.
        OpError: If the operations cannot be applied to the plan.
    """
    before = state.plan.normalized()
    state = state.model_copy(update={"plan": before})
    interpreted, applied = _interpret(text, state, deps, today)
    profile_change = any(
        isinstance(op, operations.SetThresholds)
        for op in interpreted.operations
    )
    result = proposal.Proposal(
        id=library.new_id("p"),
        created_at=datetime.datetime.now(datetime.UTC),
        source="profile_change" if profile_change else "request",
        request=text,
        reply=interpreted.reply,
        summary=clip_sentences(interpreted.summary or interpreted.reply),
        operations=interpreted.operations,
        status="answer",
        llm_backend=deps.backend.name,
        base_hash=state_hash(state),
    )
    if not interpreted.operations:
        return result
    anchor = horizon.anchor_for(applied.plan, today)
    return _develop(result, before, applied, state.rules, deps, today, anchor)


def next_anchor(current: plan.Plan, today: datetime.date) -> datetime.date:
    """Returns the horizon start a roll on `today` would move to.

    A roll moves the horizon to the coming week. A plan that fell
    behind first catches up to the current week. The horizon never
    starts before the plan does.
    """
    this_week = dates.monday_of(today)
    stored = current.horizon_start
    if stored is None:
        target = horizon.anchor_for(current, today)
    elif stored < this_week:
        target = this_week
    else:
        target = dates.add_days(this_week, 7)
    if current.blocks:
        first = dates.monday_of(min(b.start for b in current.blocks))
        target = max(target, first)
    return target


def _roll_summary(
    made: proposal.Proposal, anchor: datetime.date, hz: horizon.Horizon
) -> str:
    def label(monday: datetime.date) -> str:
        return f"{monday.strftime('%b')} {monday.day}"

    parts = [f"The plan now starts from the week of {label(anchor)}."]
    written = [
        w
        for w in made.weeks
        if w.tier == 1 and any(s.status == "added" for s in w.sessions)
    ]
    for week in written[:1]:
        count = sum(1 for s in week.sessions if s.status == "added")
        text = (
            f"The week of {label(week.week_start)} gets {count} sessions "
            f"adding up to {week.totals_after.tss} TSS"
        )
        if week.target_before is not None:
            text += f", against a target of {week.target_before.tss_target}"
        parts.append(text + ".")
    fresh = [
        w
        for w in made.weeks
        if w.tier == 2 and w.target_after and not w.target_before
    ]
    for week in fresh[:1]:
        assert week.target_after is not None
        parts.append(
            f"The week of {label(week.week_start)} gets a target of "
            f"{week.target_after.tss_target} TSS."
        )
    return " ".join(parts)


def run_roll(
    state: proposal.State, deps: Deps, today: datetime.date
) -> proposal.Proposal:
    """Runs the weekly roll.

    The horizon moves forward one week. The week that enters tier 1
    gets sessions written from its week target, the week that enters
    tier 2 gets a target, and everything already written is kept.
    Milestones are never changed here; the critic may suggest a change
    as its own item.

    Args:
        state: Current plan and rule configuration. Not modified.
        deps: Profile, season, library, LLM backend, horizon.
        today: The date of the roll.

    Returns:
        A proposal with source "weekly_roll": pending or failed, or an
        answer when there is nothing to roll.

    Raises:
        LlmError: If the LLM backend cannot produce a usable answer.
    """
    before = state.plan.normalized()
    state = state.model_copy(update={"plan": before})
    result = proposal.Proposal(
        id=library.new_id("p"),
        created_at=datetime.datetime.now(datetime.UTC),
        source="weekly_roll",
        request="Weekly roll",
        reply="",
        status="answer",
        llm_backend=deps.backend.name,
        base_hash=state_hash(state),
    )
    if not before.blocks:
        text = "Nothing to roll: the plan has no blocks yet."
        return result.model_copy(update={"reply": text, "summary": text})
    anchor = next_anchor(before, today)
    end = max(b.end for b in before.blocks)
    if anchor > end:
        text = (
            f"Nothing to roll: the plan ends on {end.strftime('%b')} {end.day}."
        )
        return result.model_copy(update={"reply": text, "summary": text})
    if before.horizon_start == anchor:
        last = horizon.detail_end(anchor, deps.horizon)
        text = (
            "Already rolled: sessions are written through "
            f"{last.strftime('%b')} {last.day}."
        )
        return result.model_copy(update={"reply": text, "summary": text})
    applied = ops_common.OpResult(plan=before)
    made = _develop(
        result, before, applied, state.rules, deps, today, anchor, True
    )
    summary = _roll_summary(made, anchor, deps.horizon)
    return made.model_copy(update={"reply": summary, "summary": summary})


def roll_due(
    current: plan.Plan,
    now: datetime.datetime,
    weekday: int = 6,
    hour: int = 18,
) -> bool:
    """Returns whether the weekly roll should run.

    The roll is due from the roll time (Sunday 6 pm by default) in the
    last week of the current horizon start, as long as rolling would
    actually move the horizon.
    """
    if not current.blocks or current.horizon_start is None:
        return False
    target = next_anchor(current, now.date())
    if target == current.horizon_start:
        return False
    if target > max(b.end for b in current.blocks):
        return False
    due = datetime.datetime.combine(
        dates.add_days(current.horizon_start, weekday),
        datetime.time(hour=hour),
    )
    return now >= due


def accept(
    state: proposal.State,
    accepted: proposal.Proposal,
    override_reason: str = "",
    approved: frozenset[str] = frozenset(),
    deps: Deps | None = None,
) -> tuple[proposal.State, proposal.Patch]:
    """Applies a proposal to the state and records the patch.

    EXCEPTION rulings are remembered so the same violation stays quiet
    unless it gets worse. LIFT rulings are stored in the rule config.
    FAIL rulings need an override reason; they are logged as overridden
    and then treated as exceptions.

    Milestone changes never apply silently. A change to an existing
    milestone that is part of the proposal must be approved by id. A
    change the coach suggests applies only if approved; approving one
    that answers a `milestone_unreachable` FAIL settles that FAIL.

    Args:
        state: The current state.
        accepted: A pending or failed proposal with its proposed plan.
        override_reason: The athlete's one-line reason for overriding.
        approved: Ids of the milestone changes the athlete checked.
        deps: When given, week targets are re-ramped in code after an
            approved suggestion moves or resizes a milestone.

    Returns:
        The new state and the patch to store in the edit history.

    Raises:
        ValueError: If the proposal cannot be accepted as asked.
    """
    if accepted.plan_after is None or accepted.status not in (
        "pending",
        "failed",
    ):
        raise ValueError("this proposal has no change to accept")
    unchecked = [
        c
        for c in accepted.milestone_changes
        if c.needs_check and c.id not in approved
    ]
    if unchecked:
        names = ", ".join(
            (c.after or c.before).title  # type: ignore[union-attr]
            for c in unchecked
        )
        raise ValueError(
            f"milestone changes need their own approval first: {names}"
        )
    chosen = [
        c
        for c in accepted.milestone_changes
        if not c.applied and c.id in approved and c.after is not None
    ]
    settled = {violation_id for c in chosen for violation_id in c.resolves}
    standing = [
        r
        for r in accepted.rulings
        if r.ruling == "FAIL" and r.violation_id not in settled
    ]
    if standing and not override_reason.strip():
        raise ValueError(
            "a FAIL ruling stands: accepting needs an override reason"
        )
    new_plan = accepted.plan_after
    if chosen:
        replaced = {c.after.id: c.after for c in chosen if c.after}
        milestones = [replaced.get(m.id, m) for m in new_plan.milestones]
        new_plan = new_plan.model_copy(
            update={"milestones": milestones}
        ).normalized()
        if deps is not None and new_plan.horizon_start is not None:
            new_plan = targets_step.reramp(
                new_plan,
                horizon.target_mondays(new_plan.horizon_start, deps.horizon),
                _context(new_plan, state.rules, deps),
            ).normalized()
    by_id = {v.id: v for v in accepted.violations}
    exceptions = {e.key: e for e in new_plan.exceptions}
    lifts = list(state.rules.lifts)
    rulings = []
    for ruling in accepted.rulings:
        violation = by_id[ruling.violation_id]
        if ruling.violation_id in settled:
            rulings.append(ruling)
            continue
        if ruling.ruling == "FAIL":
            ruling = ruling.model_copy(update={"overridden": True})
        rulings.append(ruling)
        if ruling.ruling == "LIFT":
            scope = ruling.lift_scope or proposal.LiftScope()
            lifts.append(
                profile.RuleLift(
                    rule=violation.rule,
                    start=scope.start,
                    end=scope.end,
                    reason=ruling.reason,
                )
            )
            continue
        reason = override_reason if ruling.overridden else ruling.reason
        exceptions[violation.key] = plan.AcceptedException(
            key=violation.key,
            rule=violation.rule,
            excess=violation.excess,
            reason=reason,
        )
    new_plan = new_plan.model_copy(
        update={"exceptions": list(exceptions.values())}
    )
    new_state = proposal.State(
        plan=new_plan,
        rules=state.rules.model_copy(update={"lifts": lifts}),
    )
    kept = [
        c.model_copy(update={"applied": True})
        for c in accepted.milestone_changes
        if c.applied or c in chosen
    ]
    patch = proposal.Patch(
        created_at=datetime.datetime.now(datetime.UTC),
        source=accepted.source,
        request=accepted.request,
        reply=accepted.reply,
        summary=accepted.summary,
        milestone_changes=kept,
        operations=accepted.operations,
        violations=accepted.violations,
        rulings=rulings,
        notes=accepted.notes,
        overridden=bool(standing),
        override_reason=override_reason.strip() if standing else "",
    )
    return new_state, patch
