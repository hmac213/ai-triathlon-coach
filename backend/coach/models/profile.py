"""Athlete profile, season, and rule configuration."""

import datetime
from typing import Literal

import pydantic

from coach.models import common


class Thresholds(common.CoachModel):
    """Threshold values every relative target resolves against."""

    bike_ftp_w: float
    run_threshold_pace_sec_per_mi: float
    run_threshold_hr: int
    max_hr: int
    swim_css_sec_per_100m: float = pydantic.Field(alias="swimCssSecPer100m")


class Availability(common.CoachModel):
    """Which days a sport can be trained and how often per week."""

    days: list[common.Weekday]
    max_sessions_per_week: int


class CurrentFitness(common.CoachModel):
    """Hand-seeded fitness at the start of the plan."""

    ctl: float
    weekly_hours: dict[common.Sport, float]


class TargetUnits(common.CoachModel):
    """Preferred display unit per sport."""

    bike: Literal["watts"] = "watts"
    run: Literal["pace", "hr"] = "pace"
    swim: Literal["pace"] = "pace"


class Preferences(common.CoachModel):
    """Display and scheduling preferences."""

    target_units: TargetUnits = TargetUnits()
    easy_day: common.Weekday = "mon"
    long_ride_day: common.Weekday = "sat"
    long_run_day: common.Weekday = "sun"


class AthleteProfile(common.CoachModel):
    """Everything the coach knows about the athlete."""

    name: str
    thresholds: Thresholds
    availability: dict[common.Sport, Availability]
    max_sessions_per_day: int
    weekly_hours_target: dict[common.Sport, tuple[float, float]]
    current_fitness: CurrentFitness
    limiters: list[str]
    constraints: list[str]
    preferences: Preferences = Preferences()
    standing_sessions: list[common.KeySessionSpec] = []
    background: list[str] = []


class Race(common.CoachModel):
    """A race on the season calendar."""

    name: str
    date: datetime.date
    priority: Literal["A", "B", "C"]
    distance: str
    sport: common.Sport = "run"
    est_duration_min: int = 120
    intent: str = ""


class Season(common.CoachModel):
    """The season window and its races."""

    name: str
    start: datetime.date
    end: datetime.date
    races: list[Race]


class RuleLift(common.CoachModel):
    """A rule removed by a LIFT ruling, for a range or permanently."""

    rule: str
    start: datetime.date | None = None
    end: datetime.date | None = None
    reason: str


class RuleConfig(common.CoachModel):
    """Hard-rule defaults. Editable in `data/profile.json`."""

    ctl_ramp_max_per_week: float = 6.0
    run_increase_max_pct: float = 10.0
    max_hard_sessions_load_week: int = 4
    max_hard_sessions_down_week: int = 2
    max_weeks_between_down_weeks: int = 4
    down_week_tss_range: tuple[float, float] = (0.60, 0.70)
    b_race_tss_range: tuple[float, float] = (0.60, 0.70)
    easy_day_max_tss: float = 60.0
    weekly_hours_tolerance: float = 0.1
    strength_tss: float = 30.0
    strength_counts_as_hard: bool = False
    hard_min_sec: int = 360
    hard_fraction: dict[common.Sport, float] = {
        "bike": 0.90,
        "run": 0.94,
        "swim": 0.96,
    }
    lifts: list[RuleLift] = []


class ProfileFile(common.CoachModel):
    """The contents of `data/profile.json`."""

    profile: AthleteProfile
    season: Season
    rules: RuleConfig = RuleConfig()
