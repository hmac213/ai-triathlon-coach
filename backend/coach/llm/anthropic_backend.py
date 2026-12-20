"""The Anthropic backend: tool use for structured output.

Every call offers one tool whose input schema is a Pydantic model, and
validates the tool input with that model. A missing or invalid tool
call is returned to the model as an error and retried.
"""

import dataclasses
import json
from typing import Any

import anthropic
import pydantic

from coach import blocks, dates, horizon, library, prompts
from coach.llm import base
from coach.load import fitness
from coach.models import operations, plan, proposal

_ATTEMPTS = 3
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclasses.dataclass(frozen=True)
class Settings:
    """Model names and request settings, from `data/config.json`."""

    interpret_model: str = "claude-opus-5-5"
    fill_model: str = "claude-opus-5-5"
    sketch_model: str = "claude-opus-5-5"
    critic_model: str = "claude-opus-5-5"
    effort: str = "high"
    max_tokens: int = 32000
    refusal_fallback: bool = True


def _dump(model: pydantic.BaseModel, **kwargs: Any) -> Any:
    return model.model_dump(mode="json", by_alias=True, **kwargs)


def _workout_line(workout: plan.Workout) -> dict[str, Any]:
    return {
        "id": workout.id,
        "date": workout.date.isoformat(),
        "day": dates.weekday_name(workout.date),
        "sport": workout.sport,
        "kind": workout.kind,
        "title": workout.title,
        "min": workout.est_duration_min,
        "intensity": workout.intensity,
        "key": workout.is_key_session,
        "locked": workout.locked,
        "missed": workout.missed,
    }


def _kinds(lib: library.Library) -> dict[str, list[str]]:
    """Lists the session kinds the library has, per sport."""
    out: dict[str, set[str]] = {}
    for workout in lib.workouts.values():
        out.setdefault(workout.sport, set()).add(workout.kind)
    return {sport: sorted(kinds) for sport, kinds in out.items()}


def _library_index(lib: library.Library) -> list[dict[str, Any]]:
    return [
        {
            "id": w.id,
            "sport": w.sport,
            "kind": w.kind,
            "title": w.title,
            "purpose": w.purpose,
        }
        for w in lib.workouts.values()
    ]


def _week_summary(
    current: plan.Plan, data: base.CriticInput
) -> list[dict[str, Any]]:
    totals = fitness.plan_totals(current, data.athlete)
    out = []
    for monday in sorted(totals):
        week = totals[monday]
        if week.tss <= 0:
            continue
        block, pattern = blocks.pattern_on(current, monday)
        out.append(
            {
                "weekStart": monday.isoformat(),
                "fromWeekTarget": week.from_target,
                "block": block.name if block else None,
                "pattern": pattern,
                "hours": {s: round(h, 1) for s, h in week.hours.items()},
                "tss": round(week.tss),
                "hardSessions": week.hard_sessions,
                "ctl": round(week.ctl or 0.0, 1),
                "ctlRamp": round(week.ctl_ramp or 0.0, 1),
                "tsb": round(week.tsb or 0.0, 1),
            }
        )
    return out


class AnthropicBackend:
    """Calls Claude for interpret, fill, and critique."""

    name = "anthropic"

    def __init__(
        self,
        settings: Settings,
        client: anthropic.Anthropic | None = None,
    ) -> None:
        """Initializes the backend.

        Args:
            settings: Model names and request settings.
            client: An Anthropic client; a default one when absent.
        """
        self._settings = settings
        self._client = client or anthropic.Anthropic()

    def _call[T: pydantic.BaseModel](
        self,
        *,
        model: str,
        prompt_name: str,
        tool_name: str,
        tool_description: str,
        output: type[T],
        payload: dict[str, Any],
    ) -> T:
        """Runs one structured call and returns the validated output.

        Raises:
            LlmError: If the API fails, the model declines, or the
                output is still invalid after the retries.
        """
        tool = {
            "name": tool_name,
            "description": tool_description,
            "input_schema": output.model_json_schema(by_alias=True),
            "eager_input_streaming": True,
        }
        messages: list[dict[str, Any]] = [
            {
                "role": "user",
                "content": json.dumps(payload, ensure_ascii=False),
            }
        ]
        extra: dict[str, Any] = {}
        if self._settings.refusal_fallback:
            extra = {"betas": [_FALLBACK_BETA], "fallbacks": "default"}
        problem = "no attempt made"
        for _ in range(_ATTEMPTS):
            try:
                with self._client.beta.messages.stream(
                    model=model,
                    max_tokens=self._settings.max_tokens,
                    system=prompts.load(prompt_name),
                    tools=[tool],  # type: ignore[list-item]
                    output_config={"effort": self._settings.effort},  # type: ignore[arg-type]
                    messages=messages,  # type: ignore[arg-type]
                    **extra,
                ) as stream:
                    message = stream.get_final_message()
            except anthropic.RateLimitError as err:
                raise base.LlmError(f"rate limited: {err}") from err
            except anthropic.APIStatusError as err:
                raise base.LlmError(
                    f"Anthropic API error {err.status_code}: {err.message}"
                ) from err
            except anthropic.APIConnectionError as err:
                raise base.LlmError(f"cannot reach Anthropic: {err}") from err
            if message.stop_reason == "refusal":
                raise base.LlmError("the model declined this request")
            if message.stop_reason == "max_tokens":
                raise base.LlmError(
                    f"{tool_name}: output hit the max_tokens limit"
                )
            call = next(
                (b for b in message.content if b.type == "tool_use"), None
            )
            messages.append({"role": "assistant", "content": message.content})
            if call is None:
                problem = "no tool call"
                messages.append(
                    {
                        "role": "user",
                        "content": f"Call the {tool_name} tool to answer.",
                    }
                )
                continue
            try:
                return output.model_validate(call.input)
            except pydantic.ValidationError as err:
                problem = str(err)
                messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": call.id,
                                "is_error": True,
                                "content": (
                                    "The input did not match the schema. "
                                    f"Fix it and call again.\n{problem}"
                                ),
                            }
                        ],
                    }
                )
        raise base.LlmError(f"{tool_name}: invalid output ({problem})")

    def interpret(
        self, data: base.InterpretInput
    ) -> operations.InterpretResult:
        """Turns a request into operations, each with a rationale."""
        payload: dict[str, Any] = {
            "today": data.today.isoformat(),
            "todayWeekday": dates.weekday_name(data.today),
            "request": data.request,
            "profile": _dump(data.athlete),
            "season": _dump(data.season),
            "rules": _dump(data.rules),
            "templates": [_dump(t) for t in data.library.templates.values()],
            "library": _library_index(data.library),
            "horizon": {
                "start": data.anchor.isoformat() if data.anchor else None,
                "detailWeeks": data.horizon.detail_weeks,
                "targetWeeks": data.horizon.target_weeks,
            },
            "plan": {
                "blocks": [_dump(b) for b in data.plan.blocks],
                "milestones": [_dump(m) for m in data.plan.milestones],
                "weekTargets": [
                    _dump(t)
                    for t in horizon.planning_targets(data.plan).values()
                ],
                "workouts": [_workout_line(w) for w in data.plan.workouts],
                "emphases": [_dump(e) for e in data.plan.emphases],
                "reweights": [_dump(r) for r in data.plan.reweights],
                "loadAdjustments": [
                    _dump(a) for a in data.plan.load_adjustments
                ],
            },
        }
        if data.error:
            payload["error"] = data.error
        return self._call(
            model=self._settings.interpret_model,
            prompt_name="interpret_v2",
            tool_name="propose_operations",
            tool_description=(
                "Propose the edit operations that carry out the athlete's "
                "request, with a reply to the athlete."
            ),
            output=operations.InterpretResult,
            payload=payload,
        )

    def fill(self, data: base.FillInput) -> proposal.FillResult:
        """Writes a workout for every slot."""
        first = min(s.date for s in data.slots)
        monday = dates.monday_of(first)
        block = data.plan.block_for(first)
        nearby = [
            _workout_line(w)
            for w in data.plan.workouts
            if abs((w.date - monday).days) <= 10
        ]
        payload = {
            "request": data.request,
            "profile": _dump(data.athlete),
            "block": _dump(block) if block else None,
            "weekOfBlock": blocks.week_index(block, first) + 1
            if block
            else None,
            "slots": [_dump(s) for s in data.slots],
            "existingWorkoutsNearby": nearby,
            "library": [_dump(w) for w in data.library.workouts.values()],
            "feedback": list(data.feedback),
        }
        return self._call(
            model=self._settings.fill_model,
            prompt_name="fill_v1",
            tool_name="write_workouts",
            tool_description="Write one workout for every slot.",
            output=proposal.FillResult,
            payload=payload,
        )

    def sketch(self, data: base.SketchInput) -> proposal.SketchResult:
        """Writes hours, key-session sketches and a rationale per week."""
        first = min(d.week_start for d in data.drafts)
        recent = [
            _workout_line(w)
            for w in data.plan.workouts
            if 0 < (first - w.date).days <= 14
        ]
        block_ids = {d.block_id for d in data.drafts}
        payload = {
            "request": data.request,
            "profile": _dump(data.athlete),
            "season": _dump(data.season),
            "blocks": [_dump(b) for b in data.plan.blocks if b.id in block_ids],
            "milestones": [
                _dump(m) for m in data.plan.milestones if m.week_start >= first
            ],
            "lockedSessions": [
                _workout_line(w) for w in data.plan.workouts if w.locked
            ],
            "lastTwoWeeksOfSessions": recent,
            "drafts": [_dump(d) for d in data.drafts],
            "libraryKinds": _kinds(data.library),
            "feedback": list(data.feedback),
        }
        return self._call(
            model=self._settings.sketch_model,
            prompt_name="sketch_v1",
            tool_name="write_week_targets",
            tool_description=(
                "Write hours per sport, key-session sketches and a "
                "rationale for every drafted week."
            ),
            output=proposal.SketchResult,
            payload=payload,
        )

    def critique(self, data: base.CriticInput) -> proposal.CriticResult:
        """Rules on every violation and lists other concerns."""
        payload = {
            "today": data.today.isoformat(),
            "source": data.source,
            "request": data.request,
            "milestonesBefore": [_dump(m) for m in data.plan_before.milestones],
            "milestonesAfter": [_dump(m) for m in data.plan_after.milestones],
            "weekTargetsAfter": [
                _dump(t)
                for t in horizon.planning_targets(data.plan_after).values()
            ],
            "profile": _dump(data.athlete),
            "season": _dump(data.season),
            "rules": _dump(data.rules),
            "operations": [_dump(o) for o in data.operations],
            "blocksAfter": [_dump(b) for b in data.plan_after.blocks],
            "diff": _dump(data.diff),
            "weeksAfter": _week_summary(data.plan_after, data),
            "explicitlyRequestedWorkoutIds": list(data.explicit_ids),
            "violations": [_dump(v) for v in data.violations],
        }
        return self._call(
            model=self._settings.critic_model,
            prompt_name="critic_v2",
            tool_name="submit_review",
            tool_description=(
                "Submit a ruling on every violation, plus other concerns."
            ),
            output=proposal.CriticResult,
            payload=payload,
        )
