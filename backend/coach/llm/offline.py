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
from coach.load import fitness, reach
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
        found = _resolve_milestones(found, data.plan)
        if "{peak_week}" in found.reply:
            text = found.reply.replace("{peak_week}", _describe_peak(data.plan))
            return found.model_copy(update={"reply": text, "summary": text})
        return found

    def sketch(self, data: base.SketchInput) -> proposal.SketchResult:
        """Returns code's drafts unchanged."""
        return proposal.SketchResult(
            weeks=[
                proposal.SketchedWeek(
                    week_start=d.week_start,
                    hours_by_sport=d.hours_by_sport,
                    key_sessions=d.key_sessions,
                    rationale=d.rationale,
                )
                for d in data.drafts
            ]
        )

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
        suggestions = _suggestions(data)
        fails = sum(1 for r in rulings if r.ruling == "FAIL")
        summary = (
            f"{len(rulings)} rule violation(s): {fails} not acceptable."
            if rulings
            else "No rule violations."
        )
        return proposal.CriticResult(
            rulings=rulings,
            notes=notes,
            summary=summary,
            milestone_suggestions=suggestions,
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

    if violation.rule == rule_checks.MILESTONE_UNREACHABLE:
        return ruling(
            "FAIL",
            f"{violation.message} Getting there would mean ramping "
            "faster than the limit that protects against the overuse "
            "injuries in the profile. A smaller target is proposed "
            "below; approve it, or override with a reason.",
        )
    if violation.rule == rule_checks.WEEK_TARGET:
        if violation.key.endswith(":tss") and violation.excess <= 0.10:
            return ruling(
                "EXCEPTION",
                "The sessions land within 20% of the week target, which "
                "is close enough for the week to do its job.",
            )
        return ruling(
            "FAIL",
            f"{violation.message} The week was promised by its target "
            "and the sessions do not deliver it.",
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
        if sport == "run" and violation.value < violation.limit:
            cap = _run_cap(after, monday, data)
            if violation.value >= cap - 0.3:
                return ruling(
                    "EXCEPTION",
                    f"Running is coming back from lighter weeks and is "
                    f"held to the {data.rules.run_increase_max_pct:g}% "
                    "weekly increase, so it sits under the usual range "
                    "for now. That is the hip-protecting rule doing its "
                    "job.",
                )
        if violation.value < violation.limit and _at_ramp_limit(
            after, monday, data
        ):
            return ruling(
                "EXCEPTION",
                f"This week already raises fitness about as fast as the "
                f"limit of {data.rules.ctl_ramp_max_per_week:g} CTL per "
                f"week allows, so {sport} hours sit under the usual "
                "range. More hours here would trade one rule for a "
                "riskier one.",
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


def _at_ramp_limit(
    after: plan.Plan, monday: datetime.date, data: base.CriticInput
) -> bool:
    """Returns whether a week's CTL ramp is within 1 of the limit."""
    week = fitness.plan_totals(after, data.athlete).get(monday)
    ramp = (week.ctl_ramp if week else None) or 0.0
    return ramp >= data.rules.ctl_ramp_max_per_week - 1.0


def _run_cap(
    after: plan.Plan, monday: datetime.date, data: base.CriticInput
) -> float:
    """Returns the run hours the run-increase rule allows in a week."""
    totals = fitness.plan_totals(after, data.athlete)
    run_hours = {m: t.hours["run"] for m, t in totals.items()}
    base_hours = rule_checks.run_baseline(
        run_hours,
        monday,
        min(run_hours) if run_hours else monday,
        data.athlete.current_fitness.weekly_hours.get("run", 0.0),
    )
    return base_hours * (1 + data.rules.run_increase_max_pct / 100.0)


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


def _resolve_milestones(
    found: operations.InterpretResult, current: plan.Plan
) -> operations.InterpretResult:
    """Swaps `@kind` placeholders for the id of that kind's milestone.

    Scripts are written before milestone ids exist, so they name a
    milestone by its kind.
    """
    by_kind: dict[str, str] = {
        m.kind: m.id for m in reversed(current.milestones)
    }
    out: list[operations.Operation] = []
    for op in found.operations:
        ref = getattr(op, "milestone_id", "")
        if ref.startswith("@"):
            real = by_kind.get(ref[1:])
            if real is None:
                raise base.LlmError(f"the plan has no {ref[1:]} milestone")
            op = op.model_copy(update={"milestone_id": real})
        out.append(op)
    return found.model_copy(update={"operations": out})


def _describe_peak(current: plan.Plan) -> str:
    """Describes the peak-week milestone from its targets alone."""
    peak = next((m for m in current.milestones if m.kind == "peak_week"), None)
    if peak is None:
        return "There is no peak-week milestone in the plan yet."
    targets = peak.targets
    parts = [f"{peak.title} is the week of {peak.week_start.isoformat()}"]
    if targets.hours_by_sport:
        total = sum(targets.hours_by_sport.values())
        split = ", ".join(
            f"{sport} {hours:g} h"
            for sport, hours in targets.hours_by_sport.items()
        )
        parts.append(f"about {total:g} hours ({split})")
    if targets.tss:
        parts.append(f"about {targets.tss} TSS")
    text = ", ".join(parts) + "."
    if targets.practice:
        text += " Practice: " + ", ".join(targets.practice) + "."
    return (
        f"{text} {peak.rationale} The sessions are written two weeks "
        "out, so this is the target, not the schedule."
    )


def _scaled(
    targets: plan.MilestoneTargets, factor: float
) -> plan.MilestoneTargets:
    update: dict[str, object] = {}
    if targets.hours_by_sport:
        update["hours_by_sport"] = {
            sport: round(hours * factor * 2) / 2
            for sport, hours in targets.hours_by_sport.items()
        }
    if targets.tss:
        update["tss"] = round(targets.tss * factor)
    return plan.MilestoneTargets.model_validate(update)


def _suggestions(
    data: base.CriticInput,
) -> list[proposal.MilestoneSuggestion]:
    """Proposes smaller milestones where the plan cannot reach them."""
    out = []
    after = data.plan_after
    by_id = {m.id: m for m in after.milestones}
    for violation in data.violations:
        if violation.rule != rule_checks.MILESTONE_UNREACHABLE:
            continue
        milestone = by_id.get(violation.key.split(":", 1)[1])
        if milestone is None or violation.value <= 0:
            continue
        factor = 0.97 * violation.limit / violation.value
        out.append(
            proposal.MilestoneSuggestion(
                milestone_id=milestone.id,
                targets=_scaled(milestone.targets, factor),
                reason=(
                    f"About {violation.limit:.0f} TSS is the most the "
                    "plan can reach by then inside the CTL ramp limit, "
                    "so the target is sized to that."
                ),
            )
        )
    missed = [
        op for op in data.operations if isinstance(op, operations.ReportMissed)
    ]
    if missed and not out:
        upcoming = [
            m
            for m in after.milestones
            if m.race_name is None
            and m.week_start > missed[-1].end
            and (m.targets.hours_by_sport or m.targets.tss)
            and reach.required_tss(m) is not None
        ]
        if upcoming:
            nearest = min(upcoming, key=lambda m: m.week_start)
            days = (missed[-1].end - missed[-1].start).days + 1
            out.append(
                proposal.MilestoneSuggestion(
                    milestone_id=nearest.id,
                    targets=_scaled(nearest.targets, 0.93),
                    reason=(
                        f"{days} days off cost some fitness, and the "
                        "weeks back are lighter. Trimming "
                        f"{nearest.title} by about 7% keeps the build "
                        "toward it inside the ramp limit."
                    ),
                )
            )
    return out
