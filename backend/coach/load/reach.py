"""Reachability: can the plan get to a milestone inside the hard rules?"""

import dataclasses
import datetime

from coach import blocks, dates
from coach.load import fitness
from coach.models import plan, profile

TSS_PER_HOUR = 52.0
_DOWN_SHARE = 0.65
_TOLERANCE = 1.02


@dataclasses.dataclass(frozen=True)
class Reach:
    """The numbers behind a reachability check.

    Attributes:
        required_tss: What the milestone week asks for.
        projected_tss: The most the plan can reach by that week.
        required_hours: The asked hours, when the milestone gives them.
        ctl_before: Projected fitness going into the milestone week.
    """

    required_tss: float
    projected_tss: float
    required_hours: float | None
    ctl_before: float

    @property
    def reachable(self) -> bool:
        """Whether the milestone is within reach."""
        return self.required_tss <= self.projected_tss * _TOLERANCE


def required_tss(milestone: plan.Milestone) -> float | None:
    """Returns the weekly TSS a whole-week milestone asks for, if any."""
    if milestone.day is not None:
        return None
    targets = milestone.targets
    if targets.tss:
        return float(targets.tss)
    if targets.hours_by_sport:
        return sum(targets.hours_by_sport.values()) * TSS_PER_HOUR
    return None


def project(
    current: plan.Plan,
    totals: dict[datetime.date, fitness.WeekTotals],
    milestone: plan.Milestone,
    athlete: profile.AthleteProfile,
    rules: profile.RuleConfig,
) -> Reach | None:
    """Projects the highest weekly TSS reachable in a milestone's week.

    Planned weeks before the milestone count as planned. Every later
    load week ramps CTL at the limit and every down week drops to 65%
    of the load week before it. That is the steepest path the hard
    rules allow, so anything above it cannot be reached.

    Args:
        current: The plan.
        totals: Weekly totals of the plan, targets included.
        milestone: The milestone to check.
        athlete: The profile, for the seed fitness.
        rules: Rule limits.

    Returns:
        The numbers, or None when the milestone has no weekly target.
    """
    needed = required_tss(milestone)
    if needed is None:
        return None
    goal = milestone.week_start
    known = [m for m, t in totals.items() if m < goal and t.tss > 0]
    limit = rules.ctl_ramp_max_per_week
    gain = fitness.week_gain()
    if known:
        last = max(known)
        ctl = totals[last].ctl or athlete.current_fitness.ctl
        week = dates.add_days(last, 7)
        loads = [
            totals[m].tss
            for m in sorted(known)
            if blocks.pattern_on(current, m)[1] == "load"
        ]
        last_load = loads[-1] if loads else None
    else:
        ctl = athlete.current_fitness.ctl
        week = current.horizon_start or goal
        last_load = None
    while week < goal:
        _, pattern = blocks.pattern_on(current, week)
        if pattern in ("down", "race"):
            base = last_load if last_load else ctl * 7.0
            tss = base * _DOWN_SHARE
        else:
            tss = fitness.max_week_tss(ctl, limit)
            last_load = tss
        ctl += (tss / 7.0 - ctl) * gain
        week = dates.add_days(week, 7)
    hours = milestone.targets.hours_by_sport
    return Reach(
        required_tss=needed,
        projected_tss=fitness.max_week_tss(ctl, limit),
        required_hours=sum(hours.values()) if hours else None,
        ctl_before=ctl,
    )
