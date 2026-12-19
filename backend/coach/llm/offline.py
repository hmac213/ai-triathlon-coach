"""A deterministic stand-in for the LLM, for tests and offline evals.

It does not understand language. Interpret replays scripted operations
for known requests (the eval scenarios). Fill picks library workouts by
rotation. The critic applies a fixed policy: a violation the block was
designed to cause is an EXCEPTION, anything pushed in on top is a FAIL.
"""

import collections
import datetime
import re

from coach import blocks, dates
from coach.llm import base
from coach.load import rules as rule_checks
from coach.models import operations, plan, proposal
from coach.ops import common as ops_common

_FALLBACK_KIND = "endurance"
_OVERLOAD_RULES = (
    rule_checks.HARD_SESSIONS,
    rule_checks.HARD_CONSECUTIVE,
    rule_checks.CTL_RAMP,
)


def normalize(text: str) -> str:
    """Lowercases and strips punctuation so requests can be matched."""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


class OfflineBackend:
    """Scripted interpret, rotating fill, fixed-policy critic."""

    name = "offline"

    def __init__(
        self, scripts: dict[str, operations.InterpretResult] | None = None
    ) -> None:
        """Initializes the backend.

        Args:
            scripts: Interpret results keyed by request text.
        """
        self._scripts = {normalize(k): v for k, v in (scripts or {}).items()}

    def interpret(
        self, data: base.InterpretInput
    ) -> operations.InterpretResult:
        """Replays the scripted operations for a known request.

        Raises:
            LlmError: If the request is not one of the scripted ones.
        """
        found = self._scripts.get(normalize(data.request))
        if found is None:
            raise base.LlmError(
                "No LLM is configured, so only the scripted eval requests "
                "work. Set ANTHROPIC_API_KEY (or COACH_LLM=anthropic) to "
                "use the real coach."
            )
        return found

    def fill(self, data: base.FillInput) -> proposal.FillResult:
        """Picks a library workout for each slot, rotating variants."""
        seen: dict[tuple[datetime.date, str, str], int] = (
            collections.defaultdict(int)
        )
        out = []
        for slot in data.slots:
            if slot.library_id in data.library.workouts:
                out.append(
                    proposal.FilledSlot(
                        slot_id=slot.id, library_id=slot.library_id
                    )
                )
                continue
            if slot.kind == "race":
                out.append(_race_workout(slot))
                continue
            options = data.library.of_kind(slot.sport, slot.kind)
            if not options:
                options = data.library.of_kind(slot.sport, _FALLBACK_KIND)
            if not options:
                options = sorted(
                    (
                        w
                        for w in data.library.workouts.values()
                        if w.sport == slot.sport
                    ),
                    key=lambda w: w.id,
                )
            monday = dates.monday_of(slot.date)
            key = (monday, slot.sport, slot.kind)
            week = monday.isocalendar().week
            choice = options[(week + seen[key]) % len(options)]
            seen[key] += 1
            out.append(
                proposal.FilledSlot(slot_id=slot.id, library_id=choice.id)
            )
        return proposal.FillResult(workouts=out)

    def critique(self, data: base.CriticInput) -> proposal.CriticResult:
        """Rules on each violation with a fixed, explainable policy."""
        rulings = [_rule(v, data) for v in data.violations]
        notes = _notes(data)
        fails = sum(1 for r in rulings if r.ruling == "FAIL")
        summary = (
            f"{len(rulings)} rule violation(s): {fails} not acceptable."
            if rulings
            else "No rule violations."
        )
        return proposal.CriticResult(
            rulings=rulings, notes=notes, summary=summary
        )


def _race_workout(slot: proposal.Slot) -> proposal.FilledSlot:
    target = {
        "run": plan.Target(type="pct_threshold_pace", low=94, high=100),
        "bike": plan.Target(type="pct_ftp", low=72, high=80),
        "swim": plan.Target(type="pct_css", low=95, high=102),
        "strength": plan.Target(type="rpe", low=5, high=6),
    }[slot.sport]
    minutes = slot.target_duration_min or 90
    return proposal.FilledSlot(
        slot_id=slot.id,
        title=slot.note.split(".")[0] or "Race",
        purpose="Race day: a measured fitness test.",
        description=(
            f"{slot.note} Pace it evenly, start no faster than goal "
            "pace, and treat it as data for the next block."
        ),
        steps=[
            plan.IntervalStep(
                duration_sec=minutes * 60, target=target, note="Race"
            )
        ],
    )


def _rule(
    violation: proposal.Violation, data: base.CriticInput
) -> proposal.Ruling:
    after = data.plan_after
    monday = violation.week_start
    sunday = dates.add_days(monday, 6)
    block, pattern = blocks.pattern_on(after, monday)
    explicit = [
        w
        for w in after.workouts
        if w.id in data.explicit_ids and monday <= w.date <= sunday
    ]

    def ruling(kind: proposal.RulingKind, reason: str) -> proposal.Ruling:
        return proposal.Ruling(
            violation_id=violation.id, ruling=kind, reason=reason
        )

    if explicit:
        titles = ", ".join(w.title for w in explicit)
        return ruling(
            "FAIL",
            f"Adding {titles} pushes this week past what the block was "
            f"built for: {violation.message} With a history of overuse "
            "injuries when load ramps, stacking more intensity on an "
            "already overloaded week is where the risk is. Move it to "
            "a later week or swap it for an existing session.",
        )
    if violation.rule == rule_checks.WEEKLY_HOURS:
        sport = violation.key.rsplit(":", 1)[-1]
        asked = any(
            r.start <= sunday and r.end >= monday and sport in r.sport_emphasis
            for r in after.reweights
        )
        if asked:
            return ruling(
                "EXCEPTION",
                f"You asked to change {sport} volume for these dates, "
                "so the weekly hours target does not apply here.",
            )
        neutral = ops_common.neutral_emphasis(data.athlete)
        if block is not None and sport in neutral and neutral[sport] > 0:
            weight = block.sport_emphasis.get(sport, 0.0) / neutral[sport]
            over = violation.value > violation.limit
            if (over and weight > 1.05) or (not over and weight < 0.95):
                return ruling(
                    "EXCEPTION",
                    f"{block.name} shifts emphasis "
                    f"{'toward' if over else 'away from'} {sport} by "
                    "design, so hours outside the usual range are "
                    "expected for this block.",
                )
    if block is not None and violation.rule in _OVERLOAD_RULES:
        index = blocks.week_index(block, monday)
        wanted = blocks.requested_hard_sessions(block, index, data.athlete)
        limit = (
            data.rules.max_hard_sessions_down_week
            if pattern in ("down", "race")
            else data.rules.max_hard_sessions_load_week
        )
        _, following = blocks.pattern_on(after, dates.add_days(monday, 7))
        if wanted > limit and following == "down":
            return ruling(
                "EXCEPTION",
                f"Week {index + 1} of {block.name} is overloaded on "
                f"purpose ({wanted} hard sessions requested) and a down "
                "week follows to absorb it. Allowed for this week only.",
            )
    return ruling(
        "FAIL",
        f"{violation.message} Nothing in the request or the block design "
        "justifies it.",
    )


def _notes(data: base.CriticInput) -> list[proposal.CriticNote]:
    notes = []
    for block in data.diff.blocks_added:
        if block.off_template:
            notes.append(
                proposal.CriticNote(
                    severity="info",
                    message=(
                        f"{block.name} is composed off-template from "
                        "block attributes; no saved template matched."
                    ),
                    suggested_fix=(
                        "If it works, save it as a template for reuse."
                    ),
                )
            )
    for op in data.operations:
        if isinstance(op, operations.ReweightOp):
            notes.extend(_reweight_notes(op, data))
    return notes


def _reweight_notes(
    op: operations.ReweightOp, data: base.CriticInput
) -> list[proposal.CriticNote]:
    if op.sport_emphasis.get("run", 1.0) > 0:
        return []
    weeks = round(((op.end - op.start).days + 1) / 7)
    race = next(
        (
            r
            for r in sorted(data.season.races, key=lambda r: r.date)
            if r.sport == "run" and r.date >= op.start
        ),
        None,
    )
    message = (
        f"{weeks} weeks without running will cost run fitness: expect "
        "threshold pace to slip and tendons to lose some load tolerance."
    )
    if race is not None:
        gap = (race.date - op.end).days
        message += (
            f" {race.name} is {max(gap, 0)} days after the break ends, "
            "so it becomes a poor fitness test."
        )
    return [
        proposal.CriticNote(
            severity="warn",
            message=message,
            suggested_fix=(
                "Keep two or three short easy runs per week if the "
                "reason allows it, and return at no more than "
                f"{data.rules.run_increase_max_pct:g}% per week."
            ),
        )
    ]
