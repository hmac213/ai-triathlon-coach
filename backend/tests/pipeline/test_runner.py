"""M3-M5: the whole pipeline with the offline backend."""

import datetime

import pytest

from coach.llm import base
from coach.load import rules
from coach.models import common, plan, proposal
from coach.models import operations as ops
from coach.pipeline import fill, runner

D = datetime.date
VO2 = (
    "Jan 4–Feb 14: 6-week VO2 block. Wk 1 test week: 5K TT and FTP test, "
    "keep a 2h long ride and 90' long run. Wk 2: 4–5 bike VO2 sessions. "
    "Wk 3: down week with a touch of run VO2. Wks 4–6: one run and one "
    "bike VO2 each. Ventura Half (Feb 21) is a C-race fitness test."
)


def test_generate_block_is_pending_with_exceptions(deps, loaded):
    empty = proposal.State(rules=loaded.rules)
    result = runner.run_request(VO2, empty, deps, D(2026, 12, 28))
    assert result.status == "pending"
    assert len(result.diff.blocks_added) == 1
    assert len(result.diff.added) > 80
    assert result.violations
    assert {r.ruling for r in result.rulings} == {"EXCEPTION"}
    assert all(r.reason for r in result.rulings)
    assert result.plan_after is not None
    for workout in result.plan_after.workouts:
        assert workout.purpose and workout.description
        assert workout.est_duration_min > 0


def test_accept_stores_exceptions_and_patch(deps, loaded):
    empty = proposal.State(rules=loaded.rules)
    result = runner.run_request(VO2, empty, deps, D(2026, 12, 28))
    state, patch = runner.accept(empty, result)
    assert {e.key for e in state.plan.exceptions} == {
        v.key for v in result.violations
    }
    assert patch.request == VO2 and not patch.overridden
    assert not rules.check(state.plan, deps.athlete, state.rules, deps.season)
    assert not empty.plan.workouts


def test_overreach_fails_and_needs_an_override(deps, state):
    text = "Add a hard run and a 6th VO2 ride to week 2."
    result = runner.run_request(text, state, deps, D(2027, 1, 8))
    assert result.status == "failed"
    fails = [r for r in result.rulings if r.ruling == "FAIL"]
    assert fails and all(len(r.reason) > 20 for r in fails)
    with pytest.raises(ValueError):
        runner.accept(state, result)
    new_state, patch = runner.accept(state, result, "I know the risk")
    assert patch.overridden and patch.override_reason == "I know the risk"
    assert all(r.overridden for r in patch.rulings if r.ruling == "FAIL")
    assert len(new_state.plan.workouts) == len(state.plan.workouts) + 2


def test_question_without_operations_is_an_answer(deps, state):
    class Asker:
        name = "asker"

        def interpret(self, data):
            return ops.InterpretResult(reply="Front-loaded.")

    answered = runner.run_request(
        "why?",
        state,
        runner.Deps(**{**vars(deps), "backend": Asker()}),
        D(2027, 1, 8),
    )
    assert answered.status == "answer" and answered.reply == "Front-loaded."


def test_unknown_request_offline_raises(deps, state):
    with pytest.raises(base.LlmError):
        runner.run_request("make me faster", state, deps, D(2027, 1, 8))


class _Scripted:
    """A backend that replays canned outputs and records the calls."""

    name = "scripted"

    def __init__(self, inner, operations, rulings):
        self.inner = inner
        self.operations = operations
        self.rulings = list(rulings)
        self.fill_feedback = []
        self.interpret_errors = []

    def interpret(self, data):
        self.interpret_errors.append(data.error)
        if callable(self.operations):
            return self.operations(data)
        return ops.InterpretResult(reply="ok", operations=self.operations)

    def fill(self, data):
        self.fill_feedback.append(data.feedback)
        return self.inner.fill(data)

    def critique(self, data):
        kind = self.rulings.pop(0) if self.rulings else "EXCEPTION"
        if kind is None:
            return proposal.CriticResult()
        scope = proposal.LiftScope() if kind == "LIFT" else None
        return proposal.CriticResult(
            rulings=[
                proposal.Ruling(
                    violation_id=v.id,
                    ruling=kind,
                    reason="because",
                    lift_scope=scope,
                )
                for v in data.violations
            ]
        )


def _with_backend(deps, backend):
    return runner.Deps(**{**vars(deps), "backend": backend})


def _five_vo2(state):
    block = state.plan.blocks[0]
    weekly = [list(w) for w in block.week_key_sessions or []]
    weekly[4] = [common.KeySessionSpec(sport="bike", kind="vo2", count=5)]
    return [
        ops.UpdateBlock(
            block_id=block.id,
            changes=ops.BlockChanges(week_key_sessions=weekly),
            regenerate=False,
            rationale="r",
        ),
        ops.Regenerate(start=D(2027, 2, 1), end=D(2027, 2, 7), rationale="r"),
    ]


def test_fail_goes_back_to_fill_up_to_three_times(deps, state):
    backend = _Scripted(deps.backend, _five_vo2(state), ["FAIL"] * 9)

    def varied_fill(data):
        backend.fill_feedback.append(data.feedback)
        result = deps.backend.fill(data)
        n = len(backend.fill_feedback)
        for item in result.workouts:
            item.title = f"attempt {n}"
        return result

    backend.fill = varied_fill
    result = runner.run_request(
        "x", state, _with_backend(deps, backend), D(2027, 1, 30)
    )
    assert result.status == "failed"
    assert result.fill_attempts == 4
    retries = [f for f in backend.fill_feedback if f]
    assert len(retries) == 3
    assert all(line.startswith("FAIL:") for line in retries[0])


def test_fail_then_exception_ends_pending(deps, state):
    backend = _Scripted(deps.backend, _five_vo2(state), ["FAIL", "EXCEPTION"])

    def varied_fill(data):
        result = deps.backend.fill(data)
        if data.feedback:
            for item in result.workouts:
                item.title = "rewritten"
        return result

    backend.fill = varied_fill
    result = runner.run_request(
        "x", state, _with_backend(deps, backend), D(2027, 1, 30)
    )
    assert result.status == "pending" and result.fill_attempts == 2


def test_missing_ruling_counts_as_fail(deps, state):
    backend = _Scripted(deps.backend, _five_vo2(state), [None] * 9)
    result = runner.run_request(
        "x", state, _with_backend(deps, backend), D(2027, 1, 30)
    )
    assert result.status == "failed"
    assert {r.ruling for r in result.rulings} == {"FAIL"}


def test_lift_is_stored_in_rule_config(deps, state):
    backend = _Scripted(deps.backend, _five_vo2(state), ["LIFT"])
    result = runner.run_request(
        "x", state, _with_backend(deps, backend), D(2027, 1, 30)
    )
    assert result.status == "pending"
    new_state, _ = runner.accept(state, result)
    lifted = {lift.rule for lift in new_state.rules.lifts}
    assert lifted == {v.rule for v in result.violations}
    assert not rules.check(
        new_state.plan, deps.athlete, new_state.rules, deps.season
    )
    assert not state.rules.lifts


def test_apply_error_goes_back_to_interpret_once(deps, state):
    def interpret(data):
        block_id = state.plan.blocks[0].id if data.error else "b_wrong"
        return ops.InterpretResult(
            reply="ok",
            operations=[
                ops.UpdateBlock(
                    block_id=block_id,
                    changes=ops.BlockChanges(rationale="new"),
                    rationale="r",
                )
            ],
        )

    backend = _Scripted(deps.backend, interpret, [])
    result = runner.run_request(
        "x", state, _with_backend(deps, backend), D(2027, 1, 30)
    )
    assert backend.interpret_errors[0] == ""
    assert "b_wrong" in backend.interpret_errors[1]
    assert result.diff.blocks_changed


def test_fill_schema_errors(ctx):
    slot = proposal.Slot(id="w_1", date=D(2027, 1, 5), sport="bike", kind="vo2")
    step = plan.IntervalStep(
        duration_sec=600, target=plan.Target(type="pct_ftp", low=60, high=70)
    )
    cases = [
        proposal.FillResult(workouts=[]),
        proposal.FillResult(workouts=[proposal.FilledSlot(slot_id="w_1")]),
        proposal.FillResult(
            workouts=[proposal.FilledSlot(slot_id="w_1", library_id="nope")]
        ),
        proposal.FillResult(
            workouts=[proposal.FilledSlot(slot_id="w_1", library_id="run_easy")]
        ),
        proposal.FillResult(
            workouts=[proposal.FilledSlot(slot_id="w_1", steps=[step])]
        ),
    ]
    for case in cases:
        workouts, errors = fill.build_workouts([slot], case, ctx)
        assert not workouts and len(errors) == 1
    good = proposal.FillResult(
        workouts=[
            proposal.FilledSlot(
                slot_id="w_1",
                steps=[step],
                title="Spin",
                purpose="Easy",
                description="Just spin.",
            )
        ]
    )
    workouts, errors = fill.build_workouts([slot], good, ctx)
    assert not errors and workouts[0].est_duration_min == 10
    assert workouts[0].est_tss == pytest.approx(7.0, abs=0.1)
