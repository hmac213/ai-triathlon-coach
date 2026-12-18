"""Loads templates and library workouts, and instantiates workouts."""

import dataclasses
import datetime
import json
import pathlib
import uuid

from coach.load import stress
from coach.models import common, plan, profile
from coach.models import library as library_models


def new_id(prefix: str) -> str:
    """Returns a short unique id with a prefix, e.g. "w_3fa9c2d1"."""
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


@dataclasses.dataclass(frozen=True)
class Library:
    """Block templates and structured workouts, loaded from `data/`."""

    workouts: dict[str, library_models.LibraryWorkout]
    templates: dict[str, library_models.Template]

    def of_kind(
        self, sport: common.Sport, kind: str
    ) -> list[library_models.LibraryWorkout]:
        """Returns library workouts of a sport and kind, sorted by id."""
        found = [
            w
            for w in self.workouts.values()
            if w.sport == sport and w.kind == kind
        ]
        return sorted(found, key=lambda w: w.id)


def load(data_dir: pathlib.Path) -> Library:
    """Loads and validates every template and library workout.

    Args:
        data_dir: The repository's `data/` directory.

    Returns:
        The loaded library.

    Raises:
        pydantic.ValidationError: If a file does not match its schema.
        ValueError: If two entries share an id.
    """
    workouts: dict[str, library_models.LibraryWorkout] = {}
    for path in sorted((data_dir / "workouts").glob("*.json")):
        for raw in json.loads(path.read_text()):
            workout = library_models.LibraryWorkout.model_validate(raw)
            if workout.id in workouts:
                raise ValueError(f"duplicate workout id {workout.id}")
            workouts[workout.id] = workout
    templates: dict[str, library_models.Template] = {}
    for path in sorted((data_dir / "templates").glob("*.json")):
        template = library_models.Template.model_validate(
            json.loads(path.read_text())
        )
        if template.id in templates:
            raise ValueError(f"duplicate template id {template.id}")
        templates[template.id] = template
    return Library(workouts=workouts, templates=templates)


def scale_steps(
    steps: list[plan.Step],
    flex_step: int | None,
    target_min: float,
    sport: common.Sport,
    thresholds: profile.Thresholds,
) -> list[plan.Step]:
    """Scales the flex step so the workout lasts about `target_min`.

    Args:
        steps: The workout's steps.
        flex_step: Index of the top-level interval that absorbs change.
        target_min: Desired total duration in minutes.
        sport: The workout's sport.
        thresholds: Athlete thresholds, for distance steps.

    Returns:
        New steps. Unchanged when there is no usable flex step.
    """
    if flex_step is None or not 0 <= flex_step < len(steps):
        return steps
    flex = steps[flex_step]
    if not isinstance(flex, plan.IntervalStep):
        return steps
    total = stress.steps_duration_sec(steps, sport, thresholds)
    flex_sec = stress.step_duration_sec(flex, sport, thresholds)
    wanted = max(300.0, target_min * 60.0 - (total - flex_sec))
    update: dict[str, float]
    if flex.duration_sec is not None:
        update = {"duration_sec": max(60, round(wanted / 60.0) * 60)}
    else:
        assert flex.distance_m is not None
        meters = flex.distance_m * wanted / flex_sec
        update = {"distance_m": max(100.0, round(meters / 50.0) * 50.0)}
    out = list(steps)
    out[flex_step] = flex.model_copy(update=update)
    return out


def instantiate(
    source: library_models.LibraryWorkout,
    day: datetime.date,
    athlete: profile.AthleteProfile,
    rules: profile.RuleConfig,
    duration_min: int | None = None,
    is_key_session: bool = False,
    workout_id: str | None = None,
) -> plan.Workout:
    """Builds a dated, finalized workout from a library workout.

    Args:
        source: The library workout.
        day: The date to schedule it on.
        athlete: The athlete profile.
        rules: Rule configuration, for TSS and hardness.
        duration_min: Target duration; the library default when absent.
        is_key_session: Whether the block exists for this session.
        workout_id: Id to use; a fresh one when absent.

    Returns:
        The finalized workout.
    """
    steps = source.steps
    if duration_min is not None:
        steps = scale_steps(
            steps,
            source.flex_step,
            duration_min,
            source.sport,
            athlete.thresholds,
        )
    workout = plan.Workout(
        id=workout_id or new_id("w"),
        date=day,
        sport=source.sport,
        title=source.title,
        purpose=source.purpose,
        description=source.description,
        is_key_session=is_key_session,
        steps=steps,
        kind=source.kind,
        library_id=source.id,
        flex_step=source.flex_step,
    )
    return stress.finalize(workout, athlete.thresholds, rules)


def rescale(
    workout: plan.Workout,
    duration_min: float,
    athlete: profile.AthleteProfile,
    rules: profile.RuleConfig,
) -> plan.Workout:
    """Returns the workout scaled to about `duration_min` minutes."""
    steps = scale_steps(
        workout.steps,
        workout.flex_step,
        duration_min,
        workout.sport,
        athlete.thresholds,
    )
    return stress.finalize(
        workout.model_copy(update={"steps": steps}),
        athlete.thresholds,
        rules,
    )


def natural_duration_min(
    source: library_models.LibraryWorkout, thresholds: profile.Thresholds
) -> int:
    """Returns the library workout's unscaled duration in minutes."""
    seconds = stress.steps_duration_sec(source.steps, source.sport, thresholds)
    return round(seconds / 60.0)
