"""Skeleton step: weekly targets and session placement, in code.

For each week that needs rebuilding, this sets hours per sport from the
block's load shape, week pattern and sport emphasis, then places key
sessions, long sessions, strength and easy sessions on available days.
The output is a list of slots for the fill step to write.
"""

import collections
import dataclasses
import datetime

from coach import blocks, dates, horizon, library
from coach.load import rules as rule_checks
from coach.models import common, plan, profile, proposal
from coach.ops import common as ops_common

_PATTERN_VOLUME = {"load": 1.0, "down": 0.65, "test": 0.8, "race": 0.65}
_RACE_VOLUME = {"A": 0.5, "B": 0.65, "C": 1.0}
_HARD_PREFS = {
    "load": ("tue", "thu", "sat", "sun", "wed", "fri", "mon"),
    "test": ("tue", "thu", "sat", "sun", "wed", "fri", "mon"),
    "down": ("wed", "fri", "sun", "tue", "thu", "sat", "mon"),
    "race": ("wed", "fri", "tue", "thu", "sat", "sun", "mon"),
}
_STRENGTH_PREFS = ("tue", "thu", "fri", "wed", "sat", "sun", "mon")
# Typical, minimum and maximum minutes of an easy session per sport.
_EASY_MINUTES = {
    "bike": (75, 45, 120),
    "run": (45, 30, 70),
    "swim": (40, 30, 60),
}
# Long session: share of weekly hours, minimum and maximum minutes.
_LONG = {"bike": (0.30, 90, 300), "run": (0.28, 60, 150)}
_DEFAULT_KEY_MINUTES = 60
# Placement cost at which a day counts as full for an easy session.
_CROWDED = 250.0
# Minutes from which a locked session shapes the days around it.
_BIG_LOCK = 150
# A load adjustment below this turns the week's key sessions down.
_EASE_DOWN = 0.8


@dataclasses.dataclass
class _Session:
    sport: common.Sport
    kind: str
    minutes: int
    hard: bool = False
    long: bool = False
    key: bool = False
    note: str = ""
    library_id: str | None = None
    day: datetime.date | None = None


def _round5(minutes: float) -> int:
    return int(round(minutes / 5.0)) * 5


def _load_position(block: plan.Block, index: int) -> float:
    """Returns where in the hours range a block week sits, 0 to 1."""
    patterns = [
        blocks.pattern_for(block, i) for i in range(blocks.week_count(block))
    ]
    loads = [i for i, p in enumerate(patterns) if p == "load"]
    before = sum(1 for i in loads if i < index)
    span = max(len(loads) - 1, 1)
    progress = min(before / span, 1.0) if len(loads) > 1 else 0.5
    if block.load_shape == "ramp":
        return progress
    if block.load_shape == "step_down":
        return 1.0 - progress
    if block.load_shape == "front_loaded":
        return 1.0 if before == 0 else 0.5
    return 0.5


def _emphasis(
    current: plan.Plan,
    block: plan.Block,
    sport: common.Sport,
    monday: datetime.date,
) -> float:
    """Returns the sport weight for a week, honouring reweights."""
    sunday = dates.add_days(monday, 6)
    weight = block.sport_emphasis.get(sport, 0.0)
    for record in current.reweights:
        overlaps = record.start <= sunday and record.end >= monday
        if overlaps and sport in record.sport_emphasis:
            weight = record.sport_emphasis[sport]
    return weight


def week_hours(
    current: plan.Plan,
    block: plan.Block,
    monday: datetime.date,
    athlete: profile.AthleteProfile,
) -> dict[common.Sport, float]:
    """Returns target hours per sport for one block week.

    Hours come from the profile's per-sport range, positioned by the
    block's load shape, scaled by the sport's emphasis relative to the
    athlete's normal balance, and by the week pattern.

    Args:
        current: The plan, for reweights.
        block: The block the week belongs to.
        monday: The week's Monday.
        athlete: The athlete profile.

    Returns:
        Target hours per sport, strength excluded.
    """
    index = blocks.week_index(block, monday)
    pattern = blocks.pattern_for(block, index)
    position = _load_position(block, index)
    neutral = ops_common.neutral_emphasis(athlete)
    scale = _PATTERN_VOLUME[pattern] * horizon.load_factor(current, monday)
    out: dict[common.Sport, float] = {}
    for sport, (low, high) in athlete.weekly_hours_target.items():
        if sport == "strength":
            continue
        base = low + position * (high - low)
        relative = _emphasis(current, block, sport, monday) / neutral[sport]
        if abs(relative - 1.0) < 0.1:
            relative = 1.0
        out[sport] = base * relative * scale
    return out


class _Calendar:
    """Sessions per day: existing workouts plus slots placed so far."""

    def __init__(
        self, current: plan.Plan, athlete: profile.AthleteProfile
    ) -> None:
        self.athlete = athlete
        self.days: dict[datetime.date, list[_Session]] = (
            collections.defaultdict(list)
        )
        for workout in current.workouts:
            if workout.missed:
                continue
            # A long locked session (a group ride, a local race) is
            # treated as hard so the days around it stay light.
            big = workout.locked and workout.est_duration_min >= _BIG_LOCK
            self.days[workout.date].append(
                _Session(
                    sport=workout.sport,
                    kind=workout.kind,
                    minutes=workout.est_duration_min,
                    hard=workout.intensity == "hard" or big,
                    long=workout.kind == "long" or big,
                )
            )
        self.target_run_hours = {
            m: t.hours_by_sport.get("run", 0.0)
            for m, t in horizon.planning_targets(current).items()
        }

    def run_hours(self) -> dict[datetime.date, float]:
        """Returns planned run hours per week Monday."""
        out: dict[datetime.date, float] = collections.defaultdict(float)
        out.update(self.target_run_hours)
        for day, sessions in self.days.items():
            for session in sessions:
                if session.sport == "run":
                    out[dates.monday_of(day)] += session.minutes / 60.0
        return dict(out)

    def first_week(self) -> datetime.date | None:
        """Returns the Monday of the first planned session, if any."""
        used = [d for d, s in self.days.items() if s]
        return dates.monday_of(min(used)) if used else None

    def _cost(
        self,
        day: datetime.date,
        session: _Session,
        prefs: tuple[str, ...],
    ) -> float:
        athlete = self.athlete
        name = dates.weekday_name(day)
        today = self.days[day]
        cost = float(prefs.index(name)) if name in prefs else float(len(prefs))
        if any(t.sport == session.sport for t in today):
            cost += 1000
        if any(t.kind == "race" for t in today):
            cost += 400
        if len(today) >= athlete.max_sessions_per_day:
            cost += 500
        if session.hard:
            for offset in (-1, 1):
                near = self.days.get(dates.add_days(day, offset), [])
                if any(t.hard for t in near):
                    cost += 100
            if any(t.hard for t in today):
                cost += 5
        if session.sport == "strength":
            for offset in (-1, 1):
                near = self.days.get(dates.add_days(day, offset), [])
                if any(t.sport == "strength" for t in near):
                    cost += 200
            if not any(t.hard and t.sport in ("bike", "run") for t in today):
                cost += 4
            if any(t.long for t in today):
                cost += 20
        if session.long and any(t.long for t in today):
            cost += 50
        if name == athlete.preferences.easy_day:
            gentle = (
                not session.hard
                and not session.long
                and session.sport != "strength"
                and session.minutes <= 50
            )
            cost += -10 if gentle and not today else 300
        if not prefs:
            cost += sum(t.minutes for t in today) / 60.0
        else:
            cost += sum(t.minutes for t in today) / 6000.0
        return cost

    def place(
        self,
        session: _Session,
        candidates: list[datetime.date],
        prefs: tuple[str, ...] = (),
        fixed: datetime.date | None = None,
        max_cost: float | None = None,
    ) -> datetime.date | None:
        """Places a session on the cheapest available day.

        Args:
            session: The session to place.
            candidates: Dates the session may go on.
            prefs: Weekday names in order of preference.
            fixed: A date to force, e.g. race day.
            max_cost: Give up when every day costs at least this much.

        Returns:
            The chosen date, or None when no day is acceptable.
        """
        allowed = self.athlete.availability[session.sport].days
        options = [d for d in candidates if dates.weekday_name(d) in allowed]
        if fixed is not None:
            options = [fixed]
        if not options:
            return None
        best = min(options, key=lambda d: (self._cost(d, session, prefs), d))
        if max_cost is not None and fixed is None:
            if self._cost(best, session, prefs) >= max_cost:
                return None
        self.days[best].append(session)
        return best


def _key_minutes(spec: common.KeySessionSpec, ctx: ops_common.OpContext) -> int:
    if spec.duration_min is not None:
        return spec.duration_min
    source = None
    if spec.library_id is not None:
        source = ctx.library.workouts.get(spec.library_id)
    if source is None:
        found = ctx.library.of_kind(spec.sport, spec.kind)
        source = found[0] if found else None
    if source is None:
        return _DEFAULT_KEY_MINUTES
    return library.natural_duration_min(source, ctx.athlete.thresholds)


def _sport_sessions(
    sport: common.Sport,
    hours: float,
    fraction: float,
    specs: list[common.KeySessionSpec],
    race_minutes: int,
    ctx: ops_common.OpContext,
) -> list[_Session]:
    """Builds the sessions of one sport for one week.

    `race_minutes` is the time a race in this sport already takes from
    the week's hours; a race also replaces the long session.
    """
    has_race = race_minutes > 0
    limit = ctx.athlete.availability[sport].max_sessions_per_week
    sessions: list[_Session] = []
    for spec in specs:
        if spec.sport != sport:
            continue
        count = spec.count if fraction >= 1 else round(spec.count * fraction)
        for _ in range(count):
            sessions.append(
                _Session(
                    sport=sport,
                    kind=spec.kind,
                    minutes=_key_minutes(spec, ctx),
                    hard=blocks.is_hard_kind(spec.kind),
                    long=spec.kind == "long",
                    key=True,
                    note=spec.note,
                    library_id=spec.library_id,
                )
            )
    sessions = sessions[:limit]
    if sport == "strength":
        return sessions
    total = hours * 60.0
    used = sum(s.minutes for s in sessions) + race_minutes
    long_session = next((s for s in sessions if s.long), None)
    wants_long = (
        sport in _LONG
        and long_session is None
        and not has_race
        and fraction >= 0.5
        and len(sessions) < limit
    )
    if wants_long:
        share, low, high = _LONG[sport]
        minutes = _round5(min(high, max(low, share * total)))
        if total - used >= minutes:
            long_session = _Session(
                sport=sport, kind="long", minutes=minutes, long=True
            )
            sessions.append(long_session)
            used += minutes
    remaining = total - used
    typical, low, high = _EASY_MINUTES[sport]
    room = limit - len(sessions)
    count = min(room, max(0, round(remaining / typical)))
    if count == 0 and remaining >= low and room > 0 and long_session is None:
        count = 1
    if count > 0:
        each = _round5(min(high, max(low, remaining / count)))
        for _ in range(count):
            sessions.append(
                _Session(sport=sport, kind="endurance", minutes=each)
            )
        remaining -= each * count
    if long_session is not None and abs(remaining) >= 5:
        _, low, high = _LONG[sport]
        if long_session.key:
            low, high = long_session.minutes, long_session.minutes
        long_session.minutes = _round5(
            min(high, max(low, long_session.minutes + remaining))
        )
    return sessions


def _absorb(extra: _Session, placed: list[_Session]) -> None:
    """Folds an unplaceable easy session into the sport's other ones.

    When every day is full, fewer and longer sessions keep the weekly
    hours without breaking the sessions-per-day or easy-day rules.
    """
    _, _, high = _EASY_MINUTES[extra.sport]
    same = [
        s for s in placed if s.sport == extra.sport and not s.key and not s.hard
    ]
    easy = [s for s in same if not s.long]
    left = extra.minutes
    for session in easy:
        share = min(high - session.minutes, _round5(left / len(easy)))
        if share > 0:
            session.minutes += share
            left -= share
    longs = [s for s in same if s.long]
    if longs and left >= 5:
        longs[0].minutes += _round5(left)


def _race_session(race: profile.Race) -> _Session:
    return _Session(
        sport=race.sport,
        kind="race",
        minutes=race.est_duration_min,
        hard=True,
        key=True,
        note=f"{race.name} ({race.priority} race, {race.distance}). "
        f"{race.intent}".strip(),
    )


def _drop_one_hard(
    specs: list[common.KeySessionSpec], sport: common.Sport
) -> list[common.KeySessionSpec]:
    """Removes one hard key session: the race replaces it.

    A session of the race's sport goes first; otherwise the first hard
    session of the week.
    """
    hard_specs = [s for s in specs if blocks.is_hard_kind(s.kind)]
    same = [s for s in hard_specs if s.sport == sport]
    candidates = same or hard_specs
    victim = candidates[0] if candidates else None
    out = []
    dropped = False
    for spec in specs:
        if spec is victim and not dropped:
            dropped = True
            if spec.count > 1:
                out.append(spec.model_copy(update={"count": spec.count - 1}))
            continue
        out.append(spec)
    return out


def _merge_sketches(
    specs: list[common.KeySessionSpec], target: plan.WeekTarget
) -> tuple[
    list[common.KeySessionSpec],
    dict[tuple[str, str], list[datetime.date]],
]:
    """Folds a week target's key sessions into the block's specs.

    A sketch overrides the duration of a matching spec, or is added
    as a new one. Returns the specs and the sketched days by
    (sport, kind).
    """
    out = list(specs)
    days: dict[tuple[str, str], list[datetime.date]] = collections.defaultdict(
        list
    )
    seen: dict[tuple[str, str], int] = collections.defaultdict(int)
    for sketch in target.key_sessions:
        if sketch.kind == "race":
            continue
        key = (sketch.sport, sketch.kind)
        if sketch.day is not None:
            days[key].append(sketch.day)
        seen[key] += 1
        match = next(
            (i for i, s in enumerate(out) if (s.sport, s.kind) == key), None
        )
        update = {
            "duration_min": min(480, sketch.duration_min),
            "note": sketch.intensity,
        }
        if match is None:
            out.append(
                common.KeySessionSpec(
                    sport=sketch.sport, kind=sketch.kind, **update
                )
            )
        elif seen[key] == 1:
            out[match] = out[match].model_copy(update=update)
        elif seen[key] > out[match].count:
            out[match] = out[match].model_copy(update={"count": seen[key]})
    return out, dict(days)


def _build_week(
    current: plan.Plan,
    calendar: _Calendar,
    block: plan.Block,
    monday: datetime.date,
    sport_days: dict[common.Sport, list[datetime.date]],
    ctx: ops_common.OpContext,
    target: plan.WeekTarget | None = None,
) -> list[proposal.Slot]:
    athlete = ctx.athlete
    index = blocks.week_index(block, monday)
    pattern = blocks.pattern_for(block, index)
    easing = horizon.load_factor(current, monday) < _EASE_DOWN
    specs = blocks.sessions_for_week(
        block,
        index,
        athlete.standing_sessions,
        "down" if easing else None,
    )
    hours = week_hours(current, block, monday, athlete)
    week = dates.week_dates(monday)
    race = next(
        (
            r
            for r in ctx.season.races
            if r.date in week and block.start <= r.date <= block.end
        ),
        None,
    )
    pinned: dict[tuple[str, str], list[datetime.date]] = {}
    if race is not None:
        specs = _drop_one_hard(specs, race.sport)
    if target is not None:
        hours = {
            s: target.hours_by_sport.get(s, 0.0)
            for s in ("bike", "run", "swim")
        }
        specs, pinned = _merge_sketches(specs, target)
    elif race is not None:
        hours = {s: h * _RACE_VOLUME[race.priority] for s, h in hours.items()}

    locked_minutes: dict[str, int] = collections.defaultdict(int)
    for workout in current.workouts:
        if workout.locked and workout.date in week and not workout.missed:
            locked_minutes[workout.sport] += workout.est_duration_min
    for name in ("bike", "run", "swim"):
        if name in hours and name in locked_minutes:
            taken = locked_minutes[name] / 60.0
            hours[name] = max(0.0, hours[name] - taken)

    full_run = len(sport_days.get("run", [])) == 7
    capped = pattern in ("load", "test")
    if full_run and capped and "run" in hours:
        first = calendar.first_week() or monday
        base = rule_checks.run_baseline(
            calendar.run_hours(),
            monday,
            min(first, monday),
            athlete.current_fitness.weekly_hours.get("run", 0.0),
        )
        if base > 0:
            cap = base * (1 + ctx.rules.run_increase_max_pct / 100.0)
            cap -= locked_minutes.get("run", 0) / 60.0
            hours["run"] = max(0.0, min(hours["run"], cap))

    placed: list[tuple[datetime.date, _Session]] = []

    def put(
        session: _Session,
        prefs: tuple[str, ...] = (),
        fixed: datetime.date | None = None,
    ) -> None:
        allowed = sport_days.get(session.sport, [])
        wanted = pinned.get((session.sport, session.kind), [])
        if fixed is None and wanted and wanted[0] in allowed:
            # The week target sketched this session on a day: prefer it.
            name = dates.weekday_name(wanted.pop(0))
            prefs = (name, *(p for p in prefs if p != name))
        day = calendar.place(session, allowed, prefs, fixed)
        if day is not None:
            placed.append((day, session))

    if race is not None and race.date in sport_days.get(race.sport, []):
        put(_race_session(race), fixed=race.date)

    pending: list[_Session] = []
    for sport in common.SPORTS:
        days = sport_days.get(sport)
        if not days:
            continue
        fraction = len(days) / 7.0
        pending.extend(
            _sport_sessions(
                sport,
                hours.get(sport, 0.0) * fraction,
                fraction,
                specs,
                race.est_duration_min
                if race is not None and race.sport == sport
                else 0,
                ctx,
            )
        )

    prefs = athlete.preferences
    order = {(s.sport, s.kind): i for i, s in reversed(list(enumerate(specs)))}
    hard = sorted(
        (s for s in pending if s.hard),
        key=lambda s: order.get((s.sport, s.kind), 99),
    )
    for session in hard:
        put(session, _HARD_PREFS[pattern])
    long_prefs = {
        "bike": (prefs.long_ride_day, "sat", "sun", "fri", "wed"),
        "run": (prefs.long_run_day, "sun", "sat", "fri", "wed"),
    }
    for session in pending:
        if session.long and not session.hard:
            put(session, long_prefs.get(session.sport, ("sat", "sun")))
    for session in pending:
        other_key = session.key and not session.hard and not session.long
        if other_key and session.sport != "strength":
            put(session, ("wed", "fri", "tue", "thu", "sat", "sun"))
    for session in pending:
        if session.sport == "strength":
            put(session, _STRENGTH_PREFS)
    easy = [s for s in pending if s.kind == "endurance" and not s.key]
    by_sport: dict[str, list[_Session]] = collections.defaultdict(list)
    for session in easy:
        by_sport[session.sport].append(session)
    while any(by_sport.values()):
        for sport in ("swim", "run", "bike"):
            if not by_sport[sport]:
                continue
            session = by_sport[sport].pop()
            day = calendar.place(
                session, sport_days.get(sport, []), max_cost=_CROWDED
            )
            if day is not None:
                placed.append((day, session))
            else:
                _absorb(session, [s for _, s in placed])

    return [
        proposal.Slot(
            id=library.new_id("w"),
            date=day,
            sport=session.sport,
            kind=session.kind,
            is_key_session=session.key,
            target_duration_min=session.minutes,
            library_id=session.library_id,
            note=session.note,
            week_pattern=pattern,
        )
        for day, session in sorted(placed, key=lambda p: p[0])
    ]


def build(
    current: plan.Plan,
    dirty: tuple[ops_common.DirtyRange, ...],
    ctx: ops_common.OpContext,
    targets: dict[datetime.date, plan.WeekTarget] | None = None,
) -> list[proposal.Slot]:
    """Builds slots for every dirty date that lies inside a block.

    Weeks are built in date order so each week sees the sessions placed
    before it: hard days never back onto last week's, and run volume
    ramps from the recent peak.

    Args:
        current: The plan after the operations, dirty ranges emptied.
        dirty: Ranges to rebuild.
        ctx: Profile, rules, library, season.
        targets: Week targets to build whole weeks from, by Monday.

    Returns:
        Slots for the fill step, in date order.
    """
    if not dirty:
        return []
    targets = targets or {}
    calendar = _Calendar(current, ctx.athlete)
    first = min(d.start for d in dirty)
    last = max(d.end for d in dirty)
    slots: list[proposal.Slot] = []
    for monday in dates.mondays_between(first, last):
        calendar.target_run_hours.pop(monday, None)
        for block in current.blocks:
            sport_days: dict[common.Sport, list[datetime.date]] = {}
            for day in dates.week_dates(monday):
                if not block.start <= day <= block.end:
                    continue
                for rng in dirty:
                    if not rng.start <= day <= rng.end:
                        continue
                    for sport in rng.sports or common.SPORTS:
                        days = sport_days.setdefault(sport, [])
                        if day not in days:
                            days.append(day)
            if sport_days:
                whole = all(len(d) == 7 for d in sport_days.values())
                slots.extend(
                    _build_week(
                        current,
                        calendar,
                        block,
                        monday,
                        sport_days,
                        ctx,
                        targets.get(monday) if whole else None,
                    )
                )
    return slots


def outline_weeks(
    current: plan.Plan,
    mondays: list[datetime.date],
    ctx: ops_common.OpContext,
) -> dict[datetime.date, list[proposal.Slot]]:
    """Lays out weeks as they would be built, without writing them.

    The week-target step uses this to know each tier-2 week's natural
    hours, session kinds and likely days.

    Args:
        current: The plan; the listed weeks hold no sessions but locks.
        mondays: Weeks to lay out, in date order.
        ctx: Profile, rules, library, season.

    Returns:
        The slots each week would get, by Monday.
    """
    calendar = _Calendar(current, ctx.athlete)
    out: dict[datetime.date, list[proposal.Slot]] = {}
    for monday in sorted(mondays):
        calendar.target_run_hours.pop(monday, None)
        slots: list[proposal.Slot] = []
        for block in current.blocks:
            days = [
                d
                for d in dates.week_dates(monday)
                if block.start <= d <= block.end
            ]
            if days:
                sport_days = {sport: list(days) for sport in common.SPORTS}
                slots.extend(
                    _build_week(
                        current, calendar, block, monday, sport_days, ctx
                    )
                )
        out[monday] = slots
    return out
