"""Ramp step: code sets tier-2 week targets toward the next milestone.

For each week it starts from the layout the skeleton would build, sets
the week's TSS on a path from the last load week toward the next
milestone (down weeks at 65% of the previous load week), keeps the
path inside the CTL ramp limit, and scales the hours to match. The
LLM then refines hours, key-session sketches and the rationale.
"""

import dataclasses
import datetime

from coach import blocks, dates, horizon
from coach.load import fitness, reach
from coach.load import rules as rule_checks
from coach.models import common, plan, proposal
from coach.ops import common as ops_common

_RATE = {
    ("bike", False): 48.0,
    ("bike", True): 72.0,
    ("run", False): 55.0,
    ("run", True): 80.0,
    ("swim", False): 42.0,
    ("swim", True): 58.0,
}
_INTENSITY = {
    "vo2": "VO2 intervals, 110-120% of threshold",
    "vo2_touch": "A short touch of VO2, 110-115% of threshold",
    "threshold": "Threshold intervals, 95-102% of threshold",
    "sweet_spot": "Sweet spot, 88-93% of threshold",
    "tempo": "Tempo, 80-88% of threshold",
    "test": "All-out test effort",
    "css": "Main set at CSS pace",
    "speed": "Short fast repeats, full recovery",
    "long": "Z2, steady",
    "race": "Race effort",
    "race_specific": "Race power and pace",
    "low_cadence": "Low-cadence strength work, 80-88% FTP",
}
_LABEL = {
    "vo2": "VO2",
    "vo2_touch": "VO2 touch",
    "threshold": "threshold",
    "sweet_spot": "sweet spot",
    "test": "test",
    "css": "CSS",
    "speed": "speed",
    "race_specific": "race-specific",
    "low_cadence": "low cadence",
}
_NOUN = {"bike": "ride", "run": "run", "swim": "swim", "strength": "strength"}
_DOWN_SHARE = 0.65
_ENDURANCE: tuple[common.Sport, ...] = ("bike", "run", "swim")
_RAMP_MARGIN = 0.3
_SCALE = (0.6, 1.5)
_LONG_STEP = 1.15


@dataclasses.dataclass
class _State:
    """Running values while weeks are drafted in date order."""

    ctl: dict[datetime.date, float]
    tss: dict[datetime.date, float]
    long_min: dict[common.Sport, int]
    run_hours: dict[datetime.date, float]


def _round5(minutes: float) -> int:
    return int(round(minutes / 5.0)) * 5


def title_for(sport: common.Sport, kind: str) -> str:
    """Returns a short calendar label for a session kind."""
    if kind == "long":
        return f"Long {_NOUN[sport]}"
    if kind == "race":
        return "Race"
    label = _LABEL.get(kind, kind.replace("_", " "))
    return f"{sport.capitalize()} {label}"


def natural_tss(slots: list[proposal.Slot], strength_tss: float) -> float:
    """Estimates the TSS of a laid-out week from its slots."""
    total = 0.0
    for slot in slots:
        if slot.sport == "strength":
            total += strength_tss
            continue
        hard = blocks.is_hard_kind(slot.kind)
        hours = (slot.target_duration_min or 60) / 60.0
        total += hours * _RATE[(slot.sport, hard)]
    return total


def _week_milestone(
    current: plan.Plan, monday: datetime.date
) -> tuple[plan.Milestone, float] | None:
    """Returns the next whole-week milestone with a load target."""
    found = []
    for milestone in current.milestones:
        need = reach.required_tss(milestone)
        if need is not None and milestone.week_start >= monday:
            found.append((milestone, need))
    return min(found, key=lambda f: f[0].week_start) if found else None


def _session_milestone(
    current: plan.Plan, monday: datetime.date, sport: common.Sport
) -> plan.Milestone | None:
    """Returns the next key-session milestone of a sport with a duration."""
    found = [
        m
        for m in current.milestones
        if m.day is not None
        and m.kind != "race"
        and m.targets.sport == sport
        and m.targets.duration_min
        and m.week_start >= monday
    ]
    return min(found, key=lambda m: m.week_start) if found else None


def _load_weeks(
    current: plan.Plan, first: datetime.date, last: datetime.date
) -> int:
    """Counts load-pattern weeks from `first` through `last`."""
    count = 0
    for monday in dates.mondays_between(first, last):
        if blocks.pattern_on(current, monday)[1] == "load" or monday == last:
            count += 1
    return max(count, 1)


def _last_load(
    current: plan.Plan, state: _State, monday: datetime.date
) -> float | None:
    """Returns the TSS of the nearest load week in the 6 weeks before.

    A load week with missed workouts is no reference: None is returned
    and the week is sized from its own layout instead.
    """
    for back in range(1, 7):
        week = dates.add_days(monday, -7 * back)
        tss = state.tss.get(week, 0.0)
        if blocks.pattern_on(current, week)[1] != "load":
            continue
        if horizon.disrupted(current, week):
            return None
        if tss > 0:
            return tss
    return None


def _progress_long(
    current: plan.Plan,
    monday: datetime.date,
    slots: list[proposal.Slot],
    pattern: common.WeekPattern,
    state: _State,
) -> tuple[list[proposal.Slot], list[plan.KeySessionSketch]]:
    """Steps long sessions toward the next key-session milestone.

    Returns the adjusted slots, plus sketches for milestones that fall
    in this week (they replace the week's long session of that sport).
    """
    out = list(slots)
    pinned: list[plan.KeySessionSketch] = []
    for sport in ("bike", "run"):
        milestone = _session_milestone(current, monday, sport)
        longs = [
            i
            for i, s in enumerate(out)
            if s.sport == sport and s.kind == "long"
        ]
        current_long = out[longs[0]].target_duration_min or 0 if longs else 0
        if milestone is None:
            if current_long and pattern == "load":
                state.long_min[sport] = current_long
            continue
        goal = milestone.targets.duration_min or 0
        if milestone.week_start == monday:
            assert milestone.day is not None
            pinned.append(
                plan.KeySessionSketch(
                    sport=sport,
                    kind="long",
                    duration_min=max(10, min(900, goal)),
                    intensity=milestone.targets.intensity or "Z2, steady",
                    milestone_id=milestone.id,
                    title=milestone.title,
                    day=milestone.day,
                )
            )
            out = [s for i, s in enumerate(out) if i not in longs]
            state.long_min[sport] = goal
            continue
        if not longs or pattern != "load":
            continue
        base = state.long_min.get(sport) or current_long
        left = _load_weeks(current, monday, milestone.week_start)
        stepped = base + (goal - base) / left
        stepped = min(stepped, base * _LONG_STEP, goal)
        minutes = max(current_long, _round5(stepped))
        out[longs[0]] = out[longs[0]].model_copy(
            update={"target_duration_min": minutes, "is_key_session": True}
        )
        state.long_min[sport] = minutes
    return out, pinned


def _weight(hours: dict[common.Sport, float]) -> float:
    """Estimates the TSS of a week's endurance hours at easy rates."""
    return sum(hours[s] * _RATE[(s, False)] for s in _ENDURANCE) or 1.0


def _within_limits(
    hours: dict[common.Sport, float],
    monday: datetime.date,
    pattern: common.WeekPattern,
    state: _State,
    ctx: ops_common.OpContext,
) -> dict[common.Sport, float]:
    """Holds a week's hours inside the athlete's ranges and the run ramp.

    Load weeks stay within the weekly hours ranges of the profile.
    Running never steps up faster than the run-increase rule allows.
    """
    out = dict(hours)
    if pattern == "load":
        for sport, (low, high) in ctx.athlete.weekly_hours_target.items():
            if sport in _ENDURANCE:
                out[sport] = min(high, max(low, out[sport]))
    known = [m for m, h in state.run_hours.items() if h > 0]
    base = rule_checks.run_baseline(
        state.run_hours,
        monday,
        min(known) if known else monday,
        ctx.athlete.current_fitness.weekly_hours.get("run", 0.0),
    )
    if base > 0:
        cap = base * (1 + ctx.rules.run_increase_max_pct / 100.0)
        out["run"] = min(out["run"], cap)
    return out


def _sketches(
    slots: list[proposal.Slot],
    pinned: list[plan.KeySessionSketch],
    limit: int,
) -> list[plan.KeySessionSketch]:
    """Picks the week's key sessions: hard bike and run, then long."""

    def rank(slot: proposal.Slot) -> int:
        hard = blocks.is_hard_kind(slot.kind)
        if slot.kind == "race":
            return -1
        if hard and slot.sport in ("bike", "run"):
            return 0
        if slot.kind == "long":
            return 1
        return 2 if hard else 3

    candidates = [
        s
        for s in slots
        if s.sport != "strength"
        and (
            s.is_key_session or s.kind == "long" or blocks.is_hard_kind(s.kind)
        )
    ]
    candidates.sort(key=lambda s: (rank(s), s.date))
    chosen: list[plan.KeySessionSketch] = list(pinned)
    kinds_seen: set[tuple[str, str]] = {(k.sport, k.kind) for k in pinned}
    for slot in candidates:
        if len(chosen) >= limit:
            break
        if (slot.sport, slot.kind) in kinds_seen:
            continue
        kinds_seen.add((slot.sport, slot.kind))
        chosen.append(
            plan.KeySessionSketch(
                sport=slot.sport,
                kind=slot.kind,
                duration_min=max(10, slot.target_duration_min or 60),
                intensity=_INTENSITY.get(slot.kind, slot.note or "Steady"),
                title=title_for(slot.sport, slot.kind),
                day=slot.date,
            )
        )
    return sorted(chosen, key=lambda k: (k.day or datetime.date.max, k.sport))


def drafts(
    current: plan.Plan,
    slots_by_week: dict[datetime.date, list[proposal.Slot]],
    ctx: ops_common.OpContext,
) -> list[plan.WeekTarget]:
    """Drafts a week target for each laid-out week.

    Args:
        current: The plan, without targets for the weeks being drafted.
        slots_by_week: Each week's layout from the skeleton, by Monday.
        ctx: Profile, rules, library, season.

    Returns:
        One target per week that lies in a block, in date order. The
        rationale is a plain statement of the numbers; the sketch step
        rewrites it.
    """
    totals = fitness.plan_totals(current, ctx.athlete)
    state = _State(
        ctl={m: t.ctl or 0.0 for m, t in totals.items()},
        tss={m: t.tss for m, t in totals.items()},
        long_min={},
        run_hours={m: t.hours["run"] for m, t in totals.items()},
    )
    for sport in ("bike", "run"):
        longs = [
            w.est_duration_min
            for w in current.workouts
            if w.sport == sport and w.kind == "long" and not w.missed
        ]
        if longs:
            state.long_min[sport] = longs[-1]
    limit = ctx.rules.ctl_ramp_max_per_week - _RAMP_MARGIN
    gain = fitness.week_gain()
    out: list[plan.WeekTarget] = []
    for monday in sorted(slots_by_week):
        block, pattern = blocks.pattern_on(current, monday)
        slots = slots_by_week[monday]
        if block is None:
            continue
        kind = horizon.week_type(current, monday, ctx.season)
        slots, pinned = _progress_long(current, monday, slots, pattern, state)
        natural = natural_tss(slots, ctx.rules.strength_tss)
        hours = dict.fromkeys(common.SPORTS, 0.0)
        for slot in slots:
            hours[slot.sport] += (slot.target_duration_min or 60) / 60.0
        sunday = dates.add_days(monday, 6)
        for workout in current.workouts:
            if workout.locked and monday <= workout.date <= sunday:
                hours[workout.sport] += workout.est_duration_min / 60.0
                natural += workout.est_tss
        for sketch in pinned:
            hours[sketch.sport] += sketch.duration_min / 60.0
            natural += sketch.duration_min / 60.0 * _RATE[(sketch.sport, False)]

        previous = dates.add_days(monday, -7)
        ctl = state.ctl.get(previous) or ctx.athlete.current_fitness.ctl
        last_load = _last_load(current, state, monday)
        goal = _week_milestone(current, monday)
        note = ""
        tss = natural
        on_milestone = goal is not None and goal[0].week_start == monday
        if on_milestone:
            assert goal is not None
            tss = goal[1]
            note = f"This is {goal[0].title}."
        elif kind == "race" or pattern == "race":
            note = "Race week."
        elif pattern == "down":
            if last_load:
                tss = last_load * _DOWN_SHARE
                note = "Down week at about 65% of the last load week."
            else:
                note = "Down week."
        elif pattern == "load" and goal is not None:
            base = last_load or natural
            left = _load_weeks(current, monday, goal[0].week_start)
            tss = base + (goal[1] - base) / left
            note = (
                f"One step from {base:.0f} TSS toward {goal[0].title} "
                f"({goal[1]:.0f} TSS, {left} load week(s) away)."
            )
        ease = horizon.load_factor(current, monday)
        if ease < 1.0 and not on_milestone and pattern != "race":
            tss *= ease
            note += f" Eased to {ease:.0%} while you come back."
        factor = tss / natural if natural > 0 else 1.0
        factor = min(_SCALE[1], max(_SCALE[0], factor))
        for name in _ENDURANCE:
            hours[name] *= factor
        given = on_milestone and goal and goal[0].targets.hours_by_sport
        if pattern in ("load", "test") and not given:
            eased = horizon.load_factor(current, monday) < 1.0
            fitted = _within_limits(
                hours, monday, "down" if eased else pattern, state, ctx
            )
            if fitted != hours and not on_milestone:
                tss *= _weight(fitted) / _weight(hours)
                note += " Hours kept inside your weekly ranges."
            hours = fitted
        if not on_milestone and pattern in ("load", "test"):
            cap = fitness.max_week_tss(ctl, limit)
            if tss > cap:
                for name in _ENDURANCE:
                    hours[name] *= cap / tss
                tss = cap
                note += " Held at the CTL ramp limit."
        if on_milestone:
            assert goal is not None
            given = goal[0].targets.hours_by_sport
            if given:
                hours.update(given)
        state.tss[monday] = tss
        state.run_hours[monday] = hours["run"]
        state.ctl[monday] = ctl + (tss / 7.0 - ctl) * gain
        index = blocks.week_index(block, monday) + 1
        out.append(
            plan.WeekTarget(
                week_start=monday,
                block_id=block.id,
                week_type=kind,
                hours_by_sport={s: round(h, 1) for s, h in hours.items()},
                tss_target=round(tss),
                key_sessions=_sketches(
                    slots, pinned, 2 if pattern == "down" else 3
                ),
                rationale=(
                    f"Week {index} of {block.name}, a {kind} week at "
                    f"about {tss:.0f} TSS. {note}"
                ).strip(),
            )
        )
    return out
