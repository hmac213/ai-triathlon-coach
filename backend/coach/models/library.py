"""Block templates and the workout library."""

import pydantic

from coach.models import common, plan


class LibraryWorkout(common.CoachModel):
    """A reusable structured workout.

    Attributes:
        flex_step: Index of the top-level step that absorbs duration
            changes when the workout is scaled.
    """

    id: str
    sport: common.Sport
    kind: str
    title: str
    purpose: str
    description: str = pydantic.Field(min_length=1)
    tags: list[str] = []
    steps: list[plan.Step] = pydantic.Field(min_length=1)
    flex_step: int | None = None


class Template(common.CoachModel):
    """A saved preset of block attributes and the reasoning behind it."""

    id: str
    name: str
    purpose: plan.BlockPurpose
    sport_emphasis: dict[common.Sport, float] | None = None
    intensity_distribution: plan.IntensityDistribution
    load_shape: plan.LoadShape
    week_pattern: list[common.WeekPattern]
    key_sessions: list[str]
    key_session_specs: list[common.KeySessionSpec]
    week_key_sessions: list[list[common.KeySessionSpec]] | None = None
    reasoning: str
