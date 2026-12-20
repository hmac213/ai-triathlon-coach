"""Base model and types shared by every schema."""

from typing import Literal

import pydantic
from pydantic import alias_generators

Sport = Literal["swim", "bike", "run", "strength"]
SPORTS: tuple[Sport, ...] = ("swim", "bike", "run", "strength")
Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WeekPattern = Literal["load", "down", "test", "race"]
WeekType = Literal["load", "down", "test", "peak", "race", "taper"]


class CoachModel(pydantic.BaseModel):
    """Base model: camelCase JSON, snake_case Python, no unknown fields."""

    model_config = pydantic.ConfigDict(
        alias_generator=alias_generators.to_camel,
        populate_by_name=True,
        extra="forbid",
    )


class KeySessionSpec(CoachModel):
    """A structured request for sessions of one kind in a week.

    Attributes:
        sport: The sport of the session.
        kind: Library kind, e.g. "vo2", "test", "long", "css", "strength".
        count: How many of these sessions in the week.
        library_id: A specific library workout to use, if any.
        duration_min: Target duration; the library default when absent.
        note: Free-text guidance for whoever writes the workout.
    """

    sport: Sport
    kind: str
    count: int = pydantic.Field(default=1, ge=1, le=7)
    library_id: str | None = None
    duration_min: int | None = pydantic.Field(default=None, ge=10, le=480)
    note: str = ""
