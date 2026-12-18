"""Per-workout arithmetic: duration, intensity factor, TSS, hardness.

This is the ground truth the LLM must respect. The LLM never computes
any of these numbers.
"""

from coach.models import common, plan, profile

_ZONE_FRACTION = {1: 0.55, 2: 0.70, 3: 0.83, 4: 0.95, 5: 1.06}
_METERS_PER_MILE = 1609.344
_BIKE_THRESHOLD_SPEED_MPS = 9.5


def target_fraction(target: plan.Target) -> float:
    """Returns the target midpoint as a fraction of threshold.

    Args:
        target: The step target.

    Returns:
        The intensity factor of the target; 0 for rest.
    """
    mid = (target.low + target.high) / 2.0
    if target.type in ("pct_ftp", "pct_threshold_pace", "pct_css"):
        return mid / 100.0
    if target.type == "hr_zone":
        zone = min(5, max(1, round(mid)))
        return _ZONE_FRACTION[zone]
    if mid <= 0:
        return 0.0
    return 0.35 + 0.07 * mid


def threshold_speed_mps(
    sport: common.Sport, thresholds: profile.Thresholds
) -> float:
    """Returns the athlete's threshold speed for a sport in m/s."""
    if sport == "run":
        return _METERS_PER_MILE / thresholds.run_threshold_pace_sec_per_mi
    if sport == "swim":
        return 100.0 / thresholds.swim_css_sec_per_100m
    return _BIKE_THRESHOLD_SPEED_MPS


def step_duration_sec(
    step: plan.IntervalStep,
    sport: common.Sport,
    thresholds: profile.Thresholds,
) -> float:
    """Returns the duration of one interval in seconds.

    Distance steps are converted with the athlete's threshold speed
    scaled by the target fraction.
    """
    if step.duration_sec is not None:
        return float(step.duration_sec)
    assert step.distance_m is not None
    fraction = max(target_fraction(step.target), 0.4)
    speed = threshold_speed_mps(sport, thresholds) * fraction
    return step.distance_m / speed


def flatten(steps: list[plan.Step]) -> list[plan.IntervalStep]:
    """Expands repeats into a flat list of intervals, in order."""
    out: list[plan.IntervalStep] = []
    for step in steps:
        if isinstance(step, plan.RepeatStep):
            out.extend(flatten(step.steps) * step.times)
        else:
            out.append(step)
    return out


def steps_duration_sec(
    steps: list[plan.Step],
    sport: common.Sport,
    thresholds: profile.Thresholds,
) -> float:
    """Returns the total duration of a list of steps in seconds."""
    return sum(step_duration_sec(s, sport, thresholds) for s in flatten(steps))


def intensity_factor(
    steps: list[plan.Step],
    sport: common.Sport,
    thresholds: profile.Thresholds,
) -> float:
    """Returns the duration-weighted intensity factor of the steps."""
    total = 0.0
    weighted = 0.0
    for step in flatten(steps):
        seconds = step_duration_sec(step, sport, thresholds)
        total += seconds
        weighted += seconds * target_fraction(step.target)
    return weighted / total if total else 0.0


def tss(
    steps: list[plan.Step],
    sport: common.Sport,
    thresholds: profile.Thresholds,
    rules: profile.RuleConfig,
) -> float:
    """Returns the training stress score of a workout.

    Bike and run use hours x IF^2 x 100, swim uses hours x IF^3 x 100,
    and strength is a flat estimate per session.
    """
    if sport == "strength":
        return rules.strength_tss
    hours = steps_duration_sec(steps, sport, thresholds) / 3600.0
    factor = intensity_factor(steps, sport, thresholds)
    exponent = 3 if sport == "swim" else 2
    return hours * factor**exponent * 100.0


def hard_seconds(
    steps: list[plan.Step],
    sport: common.Sport,
    thresholds: profile.Thresholds,
    fractions: dict[common.Sport, float],
) -> float:
    """Returns the seconds spent at or above the sport's fraction."""
    limit = fractions.get(sport)
    if limit is None:
        return 0.0
    return sum(
        step_duration_sec(s, sport, thresholds)
        for s in flatten(steps)
        if target_fraction(s.target) >= limit - 1e-9
    )


def classify(
    workout: plan.Workout,
    thresholds: profile.Thresholds,
    rules: profile.RuleConfig,
) -> plan.Intensity:
    """Classifies a workout as easy, moderate, or hard.

    A workout is hard when it is a test or race, or holds the sport's
    hard fraction for at least `rules.hard_min_sec` in total.
    """
    if workout.sport == "strength":
        return "hard" if rules.strength_counts_as_hard else "moderate"
    if workout.kind in ("test", "race"):
        return "hard"
    args = (workout.steps, workout.sport, thresholds)
    if hard_seconds(*args, rules.hard_fraction) >= rules.hard_min_sec:
        return "hard"
    moderate = {s: f - 0.12 for s, f in rules.hard_fraction.items()}
    if hard_seconds(*args, moderate) >= rules.hard_min_sec:
        return "moderate"
    return "easy"


def finalize(
    workout: plan.Workout,
    thresholds: profile.Thresholds,
    rules: profile.RuleConfig,
) -> plan.Workout:
    """Returns a copy with duration, TSS and intensity recomputed."""
    seconds = steps_duration_sec(workout.steps, workout.sport, thresholds)
    return workout.model_copy(
        update={
            "est_duration_min": round(seconds / 60.0),
            "est_tss": round(
                tss(workout.steps, workout.sport, thresholds, rules), 1
            ),
            "intensity": classify(workout, thresholds, rules),
        }
    )


def is_hard(workout: plan.Workout) -> bool:
    """Returns whether a finalized workout counts as a hard session."""
    return workout.intensity == "hard"
