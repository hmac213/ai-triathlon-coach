"""M2: TSS arithmetic."""

import pytest

from coach.load import stress, targets
from coach.models import plan


def _step(minutes, low, high, kind="pct_ftp"):
    return plan.IntervalStep(
        duration_sec=minutes * 60,
        target=plan.Target(type=kind, low=low, high=high),
    )


def test_one_hour_bike_at_if_075_is_56_tss(loaded):
    steps = [_step(60, 75, 75)]
    value = stress.tss(steps, "bike", loaded.profile.thresholds, loaded.rules)
    assert round(value) == 56


def test_swim_uses_cube(loaded):
    steps = [_step(60, 90, 90, "pct_css")]
    value = stress.tss(steps, "swim", loaded.profile.thresholds, loaded.rules)
    assert value == pytest.approx(72.9)


def test_strength_is_flat(loaded):
    steps = [_step(45, 5, 6, "rpe")]
    value = stress.tss(
        steps, "strength", loaded.profile.thresholds, loaded.rules
    )
    assert value == loaded.rules.strength_tss


def test_intensity_factor_is_duration_weighted(loaded):
    steps = [_step(30, 50, 50), _step(30, 100, 100)]
    factor = stress.intensity_factor(steps, "bike", loaded.profile.thresholds)
    assert factor == pytest.approx(0.75)


def test_repeats_expand(loaded):
    repeat = plan.RepeatStep(
        times=5, steps=[_step(4, 110, 110), _step(4, 50, 50)]
    )
    seconds = stress.steps_duration_sec(
        [repeat], "bike", loaded.profile.thresholds
    )
    assert seconds == 40 * 60


def test_distance_step_uses_threshold_pace(loaded):
    step = plan.IntervalStep(
        distance_m=1609.344,
        target=plan.Target(type="pct_threshold_pace", low=100, high=100),
    )
    seconds = stress.step_duration_sec(step, "run", loaded.profile.thresholds)
    assert seconds == pytest.approx(460)


def test_step_needs_exactly_one_length():
    target = plan.Target(type="pct_ftp", low=60, high=70)
    with pytest.raises(ValueError):
        plan.IntervalStep(target=target)
    with pytest.raises(ValueError):
        plan.IntervalStep(duration_sec=60, distance_m=100, target=target)


def test_targets_resolve_to_watts_pace_and_css(loaded):
    athlete = loaded.profile
    ftp = plan.Target(type="pct_ftp", low=100, high=110)
    assert targets.resolve_target(ftp, "bike", athlete) == "240-264 W"
    pace = plan.Target(type="pct_threshold_pace", low=100, high=100)
    assert targets.resolve_target(pace, "run", athlete) == "7:40-7:40 /mi"
    css = plan.Target(type="pct_css", low=100, high=100)
    assert targets.resolve_target(css, "swim", athlete) == "2:08-2:08 /100m"
    rest = plan.Target(type="rpe", low=0, high=0)
    assert targets.resolve_target(rest, "swim", athlete) == "Rest"


def test_ftp_change_updates_every_resolved_target(loaded):
    thresholds = loaded.profile.thresholds.model_copy(
        update={"bike_ftp_w": 300}
    )
    athlete = loaded.profile.model_copy(update={"thresholds": thresholds})
    ftp = plan.Target(type="pct_ftp", low=100, high=110)
    assert targets.resolve_target(ftp, "bike", athlete) == "300-330 W"
