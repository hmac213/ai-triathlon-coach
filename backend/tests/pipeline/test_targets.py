"""M8: week targets. Code fixes type and TSS; the LLM writes the rest."""

import datetime

from coach import horizon
from coach.llm import offline
from coach.models import proposal
from coach.pipeline import targets as targets_step

D = datetime.date
ANCHOR = D(2027, 1, 4)
HZ = horizon.Horizon()


class _Sketcher(offline.OfflineBackend):
    """Answers the sketch step with canned edits to code's drafts."""

    def __init__(self, edits):
        super().__init__()
        self.edits = list(edits)
        self.feedback = []

    def sketch(self, data):
        self.feedback.append(data.feedback)
        answer = super().sketch(data)
        return self.edits.pop(0)(answer)


def _plan(seed_plan, loaded):
    return horizon.convert(seed_plan, ANCHOR, HZ, loaded.season)


def _reword(answer):
    weeks = [
        w.model_copy(update={"rationale": "LLM words."}) for w in answer.weeks
    ]
    return proposal.SketchResult(weeks=weeks)


def _double_hours(answer):
    weeks = [
        w.model_copy(
            update={
                "hours_by_sport": {
                    s: 2 * h for s, h in w.hours_by_sport.items()
                }
            }
        )
        for w in answer.weeks
    ]
    return proposal.SketchResult(weeks=weeks)


def _bad_kind(answer):
    first = answer.weeks[0]
    sketch = first.key_sessions[0].model_copy(update={"kind": "fartlek"})
    weeks = [
        first.model_copy(update={"key_sessions": [sketch]}),
        *answer.weeks[1:],
    ]
    return proposal.SketchResult(weeks=weeks)


def test_llm_writes_words_and_code_keeps_type_and_tss(ctx, seed_plan, loaded):
    current = _plan(seed_plan, loaded)
    mondays = horizon.target_mondays(ANCHOR, HZ)
    drafts = targets_step.draft(current, mondays, ctx)
    backend = _Sketcher([_reword])
    built = targets_step.build("r", current, mondays, ctx, backend)
    assert [t.rationale for t in built] == ["LLM words."] * 4
    assert [(t.week_type, t.tss_target) for t in built] == [
        (d.week_type, d.tss_target) for d in drafts
    ]


def test_invalid_sketch_is_sent_back_with_the_errors(ctx, seed_plan, loaded):
    current = _plan(seed_plan, loaded)
    mondays = horizon.target_mondays(ANCHOR, HZ)
    backend = _Sketcher([_double_hours, _bad_kind, _reword])
    built = targets_step.build("r", current, mondays, ctx, backend)
    assert built[0].rationale == "LLM words."
    assert backend.feedback[0] == ()
    assert "more than 15%" in backend.feedback[1][0]
    assert "fartlek" in backend.feedback[2][0]


def test_sketch_that_stays_invalid_falls_back_to_the_drafts(
    ctx, seed_plan, loaded
):
    current = _plan(seed_plan, loaded)
    mondays = horizon.target_mondays(ANCHOR, HZ)
    backend = _Sketcher([_double_hours] * 3)
    built = targets_step.build("r", current, mondays, ctx, backend)
    assert built == targets_step.draft(current, mondays, ctx)
    assert len(backend.feedback) == 3


def test_reramp_moves_numbers_and_keeps_the_words(ctx, seed_plan, loaded):
    current = _plan(seed_plan, loaded)
    mondays = horizon.target_mondays(ANCHOR, HZ)
    worded = [
        t.model_copy(update={"rationale": "Kept.", "tss_target": 1})
        for t in current.week_targets
    ]
    current = current.model_copy(update={"week_targets": worded})
    again = targets_step.reramp(current, mondays, ctx)
    assert [t.rationale for t in again.week_targets] == ["Kept."] * 4
    assert all(t.tss_target > 300 for t in again.week_targets)
