"""The Anthropic backend: tool-use output validated by Pydantic."""

import contextlib
import datetime
import types

import pytest

from coach import horizon
from coach.llm import anthropic_backend, base
from coach.models import proposal

D = datetime.date


class _FakeClient:
    """Stands in for `anthropic.Anthropic`; replays canned tool inputs."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.beta = types.SimpleNamespace(
            messages=types.SimpleNamespace(stream=self._stream)
        )

    @contextlib.contextmanager
    def _stream(self, **kwargs):
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        reply = self.replies.pop(0)
        content = []
        if reply is not None:
            content.append(
                types.SimpleNamespace(type="tool_use", id="tu_1", input=reply)
            )
        message = types.SimpleNamespace(
            stop_reason="tool_use" if content else "end_turn",
            content=content,
        )
        yield types.SimpleNamespace(get_final_message=lambda: message)


def _fill_input(deps, state):
    slot = proposal.Slot(id="w_1", date=D(2027, 1, 5), sport="bike", kind="vo2")
    return base.FillInput(
        request="r",
        athlete=deps.athlete,
        plan=state.plan,
        slots=[slot],
        library=deps.library,
    )


def test_tool_input_is_validated_and_request_is_shaped(deps, state):
    good = {"workouts": [{"slotId": "w_1", "libraryId": "bike_vo2_5x4"}]}
    client = _FakeClient([good])
    backend = anthropic_backend.AnthropicBackend(
        anthropic_backend.Settings(), client
    )
    result = backend.fill(_fill_input(deps, state))
    assert result.workouts[0].library_id == "bike_vo2_5x4"
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["tools"][0]["name"] == "write_workouts"
    assert "slotId" in str(call["tools"][0]["input_schema"])
    assert "tool_choice" not in call and "thinking" not in call
    assert call["output_config"] == {"effort": "high"}
    assert call["fallbacks"] == "default"
    assert "workout-writing" in call["system"]


def test_invalid_output_is_sent_back_then_accepted(deps, state):
    bad = {"workouts": [{"slot": "w_1"}]}
    good = {"workouts": [{"slotId": "w_1", "libraryId": "bike_vo2_5x4"}]}
    client = _FakeClient([bad, None, good])
    backend = anthropic_backend.AnthropicBackend(
        anthropic_backend.Settings(refusal_fallback=False), client
    )
    result = backend.fill(_fill_input(deps, state))
    assert result.workouts[0].slot_id == "w_1"
    assert len(client.calls) == 3
    retry = client.calls[1]["messages"]
    assert retry[1]["role"] == "assistant"
    assert retry[2]["content"][0]["is_error"] is True
    assert "betas" not in client.calls[0]


def test_gives_up_after_repeated_invalid_output(deps, state):
    client = _FakeClient([{"nope": 1}] * 3)
    backend = anthropic_backend.AnthropicBackend(
        anthropic_backend.Settings(), client
    )
    with pytest.raises(base.LlmError):
        backend.fill(_fill_input(deps, state))


def test_interpret_and_critic_payloads_build(deps, state, loaded):
    client = _FakeClient(
        [{"reply": "ok", "operations": []}, {"rulings": [], "notes": []}]
    )
    backend = anthropic_backend.AnthropicBackend(
        anthropic_backend.Settings(), client
    )
    answer = backend.interpret(
        base.InterpretInput(
            request="q",
            today=D(2027, 1, 8),
            athlete=deps.athlete,
            season=deps.season,
            rules=loaded.rules,
            plan=state.plan,
            library=deps.library,
        )
    )
    assert answer.reply == "ok"
    review = backend.critique(
        base.CriticInput(
            request="q",
            today=D(2027, 1, 8),
            athlete=deps.athlete,
            season=deps.season,
            rules=loaded.rules,
            operations=[],
            plan_before=state.plan,
            plan_after=state.plan,
            diff=proposal.Diff(),
            violations=[],
        )
    )
    assert review.rulings == []
    assert '"weeksAfter"' in client.calls[1]["messages"][0]["content"]


def test_sketch_call_is_validated_and_shaped(deps, state):
    drafts = horizon.convert(
        state.plan, D(2027, 1, 4), horizon.Horizon(), deps.season
    ).week_targets
    week = drafts[0]
    good = {
        "weeks": [
            {
                "weekStart": week.week_start.isoformat(),
                "hoursBySport": week.hours_by_sport,
                "keySessions": [
                    {
                        "sport": "bike",
                        "kind": "vo2",
                        "durationMin": 75,
                        "intensity": "5x4 min at 115% FTP",
                    }
                ],
                "rationale": "Down week to absorb the overload.",
            }
        ]
    }
    client = _FakeClient([good])
    backend = anthropic_backend.AnthropicBackend(
        anthropic_backend.Settings(), client
    )
    result = backend.sketch(
        base.SketchInput(
            request="Weekly roll",
            athlete=deps.athlete,
            season=deps.season,
            drafts=[week],
            plan=state.plan,
            library=deps.library,
        )
    )
    assert result.weeks[0].key_sessions[0].duration_min == 75
    call = client.calls[0]
    assert call["tools"][0]["name"] == "write_week_targets"
    assert "tssTarget" in call["messages"][0]["content"]
    assert "week target" in call["system"].lower()
