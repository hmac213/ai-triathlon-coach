"""Turns workouts into what the UI shows: steps with resolved targets."""

from coach.load import targets
from coach.models import plan, profile


def step_views(
    steps: list[plan.Step],
    workout: plan.Workout,
    athlete: profile.AthleteProfile,
    depth: int = 0,
) -> list[plan.StepView]:
    """Flattens a workout's steps into display lines.

    Args:
        steps: The steps at this nesting level.
        workout: The workout, for its sport.
        athlete: The profile, for thresholds and display units.
        depth: Nesting depth of these steps.

    Returns:
        One line per interval and per repeat header.
    """
    out = []
    for step in steps:
        if isinstance(step, plan.RepeatStep):
            out.append(
                plan.StepView(depth=depth, is_repeat=True, times=step.times)
            )
            out.extend(step_views(step.steps, workout, athlete, depth + 1))
            continue
        cadence = None
        if step.cadence_rpm is not None:
            cadence = f"{step.cadence_rpm[0]}-{step.cadence_rpm[1]} rpm"
        out.append(
            plan.StepView(
                depth=depth,
                length=targets.describe_length(
                    step, workout.sport, athlete.thresholds
                ),
                target=targets.resolve_target(
                    step.target, workout.sport, athlete
                ),
                cadence=cadence,
                note=step.note,
            )
        )
    return out
