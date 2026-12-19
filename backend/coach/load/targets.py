"""Resolves relative targets to watts, pace, or heart rate for display."""

from coach.load import stress
from coach.models import common, plan, profile

_METERS_PER_MILE = 1609.344
# Heart-rate zone bounds as fractions of threshold heart rate.
_HR_ZONES = {
    1: (0.65, 0.81),
    2: (0.81, 0.89),
    3: (0.89, 0.94),
    4: (0.94, 1.00),
    5: (1.00, 1.06),
}


def format_pace(seconds: float) -> str:
    """Formats seconds as m:ss."""
    whole = round(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


def format_duration(seconds: float) -> str:
    """Formats a duration as 45s, 4:00, or 1:15:00."""
    whole = round(seconds)
    if whole < 60:
        return f"{whole}s"
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def resolve_target(
    target: plan.Target,
    sport: common.Sport,
    athlete: profile.AthleteProfile,
) -> str:
    """Resolves a relative target to the athlete's display unit.

    Args:
        target: The relative target.
        sport: The sport of the workout.
        athlete: The profile holding thresholds and unit preferences.

    Returns:
        Display text such as "259-283 W", "6:58-7:18 /mi" or "Rest".
    """
    thresholds = athlete.thresholds
    low, high = target.low, target.high
    if target.type == "pct_ftp":
        ftp = thresholds.bike_ftp_w
        return f"{round(ftp * low / 100)}-{round(ftp * high / 100)} W"
    if target.type == "pct_threshold_pace":
        if athlete.preferences.target_units.run == "hr":
            hr = thresholds.run_threshold_hr
            # Heart rate tracks effort loosely; cap at max HR.
            lo = min(thresholds.max_hr, round(hr * min(low, 106) / 100))
            hi = min(thresholds.max_hr, round(hr * min(high, 106) / 100))
            return f"{lo}-{hi} bpm"
        pace = thresholds.run_threshold_pace_sec_per_mi
        slow = format_pace(pace / (low / 100))
        fast = format_pace(pace / (high / 100))
        return f"{fast}-{slow} /mi"
    if target.type == "pct_css":
        css = thresholds.swim_css_sec_per_100m
        slow = format_pace(css / (low / 100))
        fast = format_pace(css / (high / 100))
        return f"{fast}-{slow} /100m"
    if target.type == "hr_zone":
        lo_zone = min(5, max(1, round(low)))
        hi_zone = min(5, max(1, round(high)))
        hr = thresholds.run_threshold_hr
        lo = round(hr * _HR_ZONES[lo_zone][0])
        hi = min(thresholds.max_hr, round(hr * _HR_ZONES[hi_zone][1]))
        zone = (
            f"Z{lo_zone}" if lo_zone == hi_zone else (f"Z{lo_zone}-{hi_zone}")
        )
        return f"{zone} ({lo}-{hi} bpm)"
    if high <= 0:
        return "Rest"
    if low == high:
        return f"RPE {low:g}"
    return f"RPE {low:g}-{high:g}"


def describe_length(
    step: plan.IntervalStep,
    sport: common.Sport,
    thresholds: profile.Thresholds,
) -> str:
    """Returns the step's own length: a distance or a duration."""
    if step.distance_m is not None:
        return f"{step.distance_m:g} m"
    return format_duration(stress.step_duration_sec(step, sport, thresholds))
