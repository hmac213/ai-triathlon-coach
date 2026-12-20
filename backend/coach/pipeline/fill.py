"""Fill step: turn the LLM's answer for each slot into a real workout.

The LLM picks a library workout or composes steps and writes the words.
Code builds the workout and computes duration and TSS.
"""

from coach import library
from coach.load import stress
from coach.models import plan, proposal
from coach.ops import common as ops_common


def build_workouts(
    slots: list[proposal.Slot],
    filled: proposal.FillResult,
    ctx: ops_common.OpContext,
) -> tuple[list[plan.Workout], list[str]]:
    """Builds finalized workouts from the fill step's output.

    Args:
        slots: The slots that were sent to the fill step.
        filled: The fill step's structured output.
        ctx: Profile, rules, library.

    Returns:
        The workouts built, and a list of schema errors. Any error
        sends the slots back to the fill step.
    """
    answers = {f.slot_id: f for f in filled.workouts}
    workouts: list[plan.Workout] = []
    errors: list[str] = []
    for slot in slots:
        answer = answers.get(slot.id)
        if answer is None:
            errors.append(f"slot {slot.id}: no workout returned")
            continue
        if answer.steps is None and answer.library_id is None:
            errors.append(f"slot {slot.id}: give libraryId or steps")
            continue
        if answer.steps is not None:
            missing = [
                name
                for name in ("title", "purpose", "description")
                if not getattr(answer, name)
            ]
            if missing:
                errors.append(
                    f"slot {slot.id}: custom workout is missing "
                    f"{', '.join(missing)}"
                )
                continue
            workout = plan.Workout(
                id=slot.id,
                date=slot.date,
                sport=slot.sport,
                title=answer.title or "",
                purpose=answer.purpose or "",
                description=answer.description or "",
                is_key_session=slot.is_key_session,
                steps=answer.steps,
                kind=slot.kind,
                locked=slot.locked,
            )
            workouts.append(
                stress.finalize(workout, ctx.athlete.thresholds, ctx.rules)
            )
            continue
        source = ctx.library.workouts.get(answer.library_id or "")
        if source is None:
            errors.append(
                f"slot {slot.id}: unknown libraryId {answer.library_id!r}"
            )
            continue
        if source.sport != slot.sport:
            errors.append(
                f"slot {slot.id}: {source.id} is a {source.sport} "
                f"workout but the slot is {slot.sport}"
            )
            continue
        workout = library.instantiate(
            source,
            slot.date,
            ctx.athlete,
            ctx.rules,
            duration_min=slot.target_duration_min,
            is_key_session=slot.is_key_session,
            workout_id=slot.id,
        )
        words = {
            "title": answer.title or slot.title,
            "purpose": answer.purpose,
            "description": answer.description,
        }
        workouts.append(
            workout.model_copy(
                update={
                    **{k: v for k, v in words.items() if v},
                    "locked": slot.locked,
                }
            )
        )
    return workouts, errors
