"""Targets step: week targets for tier 2, code first, then the LLM.

Code lays the weeks out and sets each week's type and TSS (the ramp).
The LLM writes the per-sport hours, the key-session sketches and the
rationale. Code validates the answer and falls back to its own draft.
"""

import datetime

from coach import dates
from coach.llm import base
from coach.models import common, plan, proposal
from coach.ops import common as ops_common
from coach.pipeline import ramp, skeleton

_ATTEMPTS = 3
_HOURS_TOLERANCE = 0.15
_MAX_KEYS = 4


def without_targets(
    current: plan.Plan, mondays: list[datetime.date]
) -> plan.Plan:
    """Returns the plan without the week targets of the given weeks."""
    drop = set(mondays)
    kept = [t for t in current.week_targets if t.week_start not in drop]
    return current.model_copy(update={"week_targets": kept})


def draft(
    current: plan.Plan,
    mondays: list[datetime.date],
    ctx: ops_common.OpContext,
) -> list[plan.WeekTarget]:
    """Drafts week targets in code: layout, then the ramp.

    Args:
        current: The plan; targets for `mondays` are ignored.
        mondays: The tier-2 weeks to draft.
        ctx: Profile, rules, library, season.

    Returns:
        One draft per week that lies in a block.
    """
    current = without_targets(current, mondays)
    layout = skeleton.outline_weeks(current, mondays, ctx)
    return ramp.drafts(current, layout, ctx)


def _merge(
    drafts: list[plan.WeekTarget],
    answer: proposal.SketchResult,
    ctx: ops_common.OpContext,
) -> tuple[list[plan.WeekTarget], list[str]]:
    """Validates the LLM's weeks against the drafts."""
    given = {w.week_start: w for w in answer.weeks}
    out: list[plan.WeekTarget] = []
    errors: list[str] = []
    for item in drafts:
        label = item.week_start.isoformat()
        week = given.get(item.week_start)
        if week is None:
            errors.append(f"week {label}: no answer")
            continue
        endurance: tuple[common.Sport, ...] = ("bike", "run", "swim")
        asked = sum(item.hours_by_sport.get(s, 0.0) for s in endurance)
        got = sum(week.hours_by_sport.get(s, 0.0) for s in endurance)
        if any(h < 0 for h in week.hours_by_sport.values()):
            errors.append(f"week {label}: negative hours")
        if asked > 0 and abs(got / asked - 1.0) > _HOURS_TOLERANCE:
            errors.append(
                f"week {label}: bike+run+swim hours {got:.1f} are more "
                f"than 15% from the draft's {asked:.1f}; the TSS target "
                "is fixed, so total hours must stay close"
            )
        if not 1 <= len(week.key_sessions) <= _MAX_KEYS:
            errors.append(f"week {label}: give 1 to {_MAX_KEYS} key sessions")
        sunday = dates.add_days(item.week_start, 6)
        sketches = []
        for sketch in week.key_sessions:
            known = sketch.kind == "race" or ctx.library.of_kind(
                sketch.sport, sketch.kind
            )
            if not known:
                errors.append(
                    f"week {label}: no {sketch.sport} library workout of "
                    f"kind {sketch.kind!r}; use a kind from the library"
                )
            day = sketch.day
            if day is not None and not item.week_start <= day <= sunday:
                day = None
            title = sketch.title or ramp.title_for(sketch.sport, sketch.kind)
            sketches.append(
                sketch.model_copy(update={"day": day, "title": title})
            )
        kept_ids = {s.milestone_id for s in sketches}
        for pinned in item.key_sessions:
            if pinned.milestone_id and pinned.milestone_id not in kept_ids:
                sketches.append(pinned)
        hours = {
            sport: round(week.hours_by_sport.get(sport, 0.0), 1)
            for sport in common.SPORTS
        }
        out.append(
            item.model_copy(
                update={
                    "hours_by_sport": hours,
                    "key_sessions": sketches,
                    "rationale": week.rationale.strip() or item.rationale,
                }
            )
        )
    return out, errors


def build(
    request: str,
    current: plan.Plan,
    mondays: list[datetime.date],
    ctx: ops_common.OpContext,
    backend: base.Backend,
) -> list[plan.WeekTarget]:
    """Builds week targets for the given tier-2 weeks.

    Args:
        request: The athlete's request, or the trigger.
        current: The plan after the operations.
        mondays: The weeks that need a target.
        ctx: Profile, rules, library, season.
        backend: The LLM backend.

    Returns:
        The targets. If the LLM's answer stays invalid, code's own
        drafts are returned, so this step never fails a proposal.
    """
    drafts = draft(current, mondays, ctx)
    if not drafts:
        return []
    feedback: tuple[str, ...] = ()
    base_plan = without_targets(current, mondays)
    for _ in range(_ATTEMPTS):
        answer = backend.sketch(
            base.SketchInput(
                request=request,
                athlete=ctx.athlete,
                season=ctx.season,
                plan=base_plan,
                drafts=drafts,
                library=ctx.library,
                feedback=feedback,
            )
        )
        merged, errors = _merge(drafts, answer, ctx)
        if not errors:
            return merged
        feedback = tuple(errors)
    return drafts


def reramp(
    current: plan.Plan,
    mondays: list[datetime.date],
    ctx: ops_common.OpContext,
) -> plan.Plan:
    """Recomputes TSS and hours of existing targets, in code only.

    Used when a milestone changes on accept: the path toward it moves,
    while each week's sketches and rationale stay as written.
    """
    have = {t.week_start: t for t in current.week_targets}
    fresh = {
        d.week_start: d
        for d in draft(current, [m for m in mondays if m in have], ctx)
    }
    targets = []
    for target in current.week_targets:
        new = fresh.get(target.week_start)
        if new is not None:
            target = target.model_copy(
                update={
                    "tss_target": new.tss_target,
                    "hours_by_sport": new.hours_by_sport,
                    "week_type": new.week_type,
                }
            )
        targets.append(target)
    return current.model_copy(update={"week_targets": targets})
