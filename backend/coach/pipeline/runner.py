"""Runs one request through the whole pipeline and returns a proposal."""

import concurrent.futures
import dataclasses
import datetime

from coach import dates, library
from coach.llm import base
from coach.load import rules as rule_checks
from coach.models import operations, plan, profile, proposal
from coach.ops import apply as ops_apply
from coach.ops import common as ops_common
from coach.pipeline import diff as diff_step
from coach.pipeline import fill as fill_step
from coach.pipeline import fit as fit_step
from coach.pipeline import skeleton

_SCHEMA_RETRIES = 3


@dataclasses.dataclass(frozen=True)
class Deps:
    """What the pipeline needs besides the request and the state."""

    athlete: profile.AthleteProfile
    season: profile.Season
    library: library.Library
    backend: base.Backend
    max_fill_retries: int = 3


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
    ]


def _interpret(
    text: str, state: proposal.State, deps: Deps, today: datetime.date
) -> tuple[operations.InterpretResult, ops_common.OpResult]:
    """Interprets and applies; an apply error gets one more try."""
    ctx = ops_common.OpContext(
        athlete=deps.athlete,
        rules=state.rules,
        library=deps.library,
        season=deps.season,
    )
    error = ""
    for attempt in range(2):
        interpreted = deps.backend.interpret(
            base.InterpretInput(
                request=text,
                today=today,
                athlete=deps.athlete,
                season=deps.season,
                rules=state.rules,
                plan=state.plan,
                library=deps.library,
                error=error,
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


def run_request(
    text: str,
    state: proposal.State,
    deps: Deps,
    today: datetime.date,
) -> proposal.Proposal:
    """Runs the pipeline for one request.

    Interpret (LLM), apply (code), skeleton (code), fill (LLM), fit and
    check (code), critique and rule (LLM), resolve (code).

    Args:
        text: The athlete's request in plain language.
        state: Current plan and rule configuration. Not modified.
        deps: Profile, season, library, LLM backend.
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
    result = proposal.Proposal(
        id=library.new_id("p"),
        created_at=datetime.datetime.now(datetime.UTC),
        request=text,
        reply=interpreted.reply,
        operations=interpreted.operations,
        status="answer",
        llm_backend=deps.backend.name,
    )
    if not interpreted.operations:
        return result

    ctx = ops_common.OpContext(
        athlete=deps.athlete,
        rules=state.rules,
        library=deps.library,
        season=deps.season,
    )
    slots = [
        *applied.slots,
        *skeleton.build(applied.plan, applied.dirty, ctx),
    ]
    explicit = set(applied.explicit_ids)
    workouts = _fill(text, applied.plan, slots, (), deps, ctx)
    new_ids = {w.id for w in workouts}
    current = _with_workouts(applied.plan, workouts)
    current = fit_step.fit(current, new_ids - explicit, ctx).normalized()

    attempts = 0
    while True:
        violations = rule_checks.check(
            current, deps.athlete, state.rules, deps.season
        )
        difference = diff_step.compute(before, current)
        critic = deps.backend.critique(
            base.CriticInput(
                request=text,
                today=today,
                athlete=deps.athlete,
                season=deps.season,
                rules=state.rules,
                operations=interpreted.operations,
                plan_before=before,
                plan_after=current,
                diff=difference,
                violations=violations,
                explicit_ids=tuple(explicit),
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
        retried = fit_step.fit(retried, new_ids - explicit, ctx).normalized()
        if retried == current:
            break
        current = retried

    return result.model_copy(
        update={
            "status": "failed" if failed else "pending",
            "diff": difference,
            "violations": violations,
            "rulings": rulings,
            "notes": critic.notes,
            "critic_summary": critic.summary,
            "fill_attempts": attempts + 1,
            "plan_after": current,
        }
    )


def accept(
    state: proposal.State,
    accepted: proposal.Proposal,
    override_reason: str = "",
) -> tuple[proposal.State, proposal.Patch]:
    """Applies a proposal to the state and records the patch.

    EXCEPTION rulings are remembered so the same violation stays quiet
    unless it gets worse. LIFT rulings are stored in the rule config.
    FAIL rulings need an override reason; they are logged as overridden
    and then treated as exceptions.

    Args:
        state: The current state.
        accepted: A pending or failed proposal with its proposed plan.
        override_reason: The athlete's one-line reason for overriding.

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
    has_fail = any(r.ruling == "FAIL" for r in accepted.rulings)
    if has_fail and not override_reason.strip():
        raise ValueError(
            "a FAIL ruling stands: accepting needs an override reason"
        )
    by_id = {v.id: v for v in accepted.violations}
    exceptions = {e.key: e for e in accepted.plan_after.exceptions}
    lifts = list(state.rules.lifts)
    rulings = []
    for ruling in accepted.rulings:
        violation = by_id[ruling.violation_id]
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
    new_plan = accepted.plan_after.model_copy(
        update={"exceptions": list(exceptions.values())}
    )
    new_state = proposal.State(
        plan=new_plan,
        rules=state.rules.model_copy(update={"lifts": lifts}),
    )
    patch = proposal.Patch(
        created_at=datetime.datetime.now(datetime.UTC),
        request=accepted.request,
        reply=accepted.reply,
        operations=accepted.operations,
        violations=accepted.violations,
        rulings=rulings,
        notes=accepted.notes,
        overridden=has_fail,
        override_reason=override_reason.strip() if has_fail else "",
    )
    return new_state, patch
