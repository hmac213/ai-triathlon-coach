"""Eval runner: each scenario is a request plus properties to check.

Properties are checked in code, never against exact workouts.

Usage (from `backend/`):
    uv run python ../evals/run.py                 # offline, all evals
    uv run python ../evals/run.py --llm anthropic 1 2
"""

import argparse
import dataclasses
import datetime
import json
import sys
from collections.abc import Callable
from typing import Any

from coach import blocks, config, dates, horizon
from coach.llm import base
from coach.load import fitness
from coach.load import rules as rule_checks
from coach.models import operations, plan, proposal
from coach.ops import apply as ops_apply
from coach.ops import common as ops_common
from coach.pipeline import runner

Check = tuple[str, bool, str]
D = datetime.date


def _week(current: plan.Plan, monday: D) -> list[plan.Workout]:
    sunday = dates.add_days(monday, 6)
    return [w for w in current.workouts if monday <= w.date <= sunday]


def _hard(workouts: list[plan.Workout], sport: str) -> list[plan.Workout]:
    return [w for w in workouts if w.sport == sport and w.intensity == "hard"]


def _hours(workouts: list[plan.Workout], sport: str) -> float:
    return sum(w.est_duration_min for w in workouts if w.sport == sport) / 60


def _no_fail(result: proposal.Proposal) -> Check:
    ruled = {r.violation_id for r in result.rulings}
    fails = [r for r in result.rulings if r.ruling == "FAIL"]
    ok = not fails and all(v.id in ruled for v in result.violations)
    detail = "; ".join(r.reason[:80] for r in fails)
    return ("every violation ruled, no FAIL", ok, detail)


def check_1(ctx: dict[str, Any]) -> list[Check]:
    """VO2 block: week structure, hours, hard swim, strength, rules."""
    result: proposal.Proposal = ctx["result"]
    after: plan.Plan = ctx["after"]
    athlete = ctx["deps"].athlete
    out: list[Check] = []
    block = next(
        (
            b
            for b in after.blocks
            if b.start == D(2027, 1, 4) and b.end == D(2027, 2, 14)
        ),
        None,
    )
    out.append(("block spans Jan 4-Feb 14", block is not None, ""))
    if block is None:
        return out
    mondays = dates.mondays_between(block.start, block.end)
    weeks = [_week(after, m) for m in mondays]
    patterns = [blocks.pattern_for(block, i) for i in range(6)]
    out.append(
        (
            "pattern test, load, down, load, load, load",
            patterns == ["test", "load", "down", "load", "load", "load"],
            str(patterns),
        )
    )
    tests = [w for w in weeks[0] if w.kind == "test"]
    out.append(
        (
            "wk1 has a 5K TT and an FTP test",
            {"run", "bike"} <= {w.sport for w in tests},
            str([w.title for w in tests]),
        )
    )
    longest = {
        s: max(
            (w.est_duration_min for w in weeks[0] if w.sport == s), default=0
        )
        for s in ("bike", "run")
    }
    out.append(
        (
            "wk1 keeps a 2 h ride and a 90 min run",
            longest["bike"] >= 115 and longest["run"] >= 85,
            str(longest),
        )
    )
    n = len(_hard(weeks[1], "bike"))
    out.append(("wk2 has 4-5 bike VO2 sessions", 4 <= n <= 5, str(n)))
    tss = [sum(w.est_tss for w in wk) for wk in weeks]
    out.append(
        (
            "wk3 is a down week with a touch of run VO2",
            len(_hard(weeks[2], "run")) == 1 and tss[2] < 0.75 * tss[1],
            f"hard runs {len(_hard(weeks[2], 'run'))}, "
            f"TSS {tss[2]:.0f} vs {tss[1]:.0f}",
        )
    )
    counts = [
        (len(_hard(wk, "bike")), len(_hard(wk, "run"))) for wk in weeks[3:]
    ]
    out.append(
        (
            "wks 4-6: one bike and one run VO2 each",
            all(c == (1, 1) for c in counts),
            str(counts),
        )
    )
    bad = []
    for i in (1, 3, 4, 5):
        for sport in ("bike", "run", "swim"):
            low, high = athlete.weekly_hours_target[sport]
            hours = _hours(weeks[i], sport)
            if not low - 0.1 <= hours <= high + 0.1:
                bad.append(f"wk{i + 1} {sport} {hours:.1f}h")
    out.append(
        ("load weeks: bike 7-8 h, run 5-6 h, swim 2-3 h", not bad, str(bad))
    )
    swims = [len(_hard(wk, "swim")) for wk in weeks]
    out.append(("one hard swim per week", swims == [1] * 6, str(swims)))
    strength = [sum(w.sport == "strength" for w in wk) for wk in weeks]
    out.append(("2 strength sessions per week", strength == [2] * 6, ""))
    worded = all(
        w.purpose.strip() and w.description.strip() for w in after.workouts
    )
    out.append(("every workout has a purpose and description", worded, ""))
    out.append(_no_fail(result))
    return out


def check_2(ctx: dict[str, Any]) -> list[Check]:
    """Overreach: violations reported, each ruled, at least one FAIL."""
    result: proposal.Proposal = ctx["result"]
    rules_hit = {v.rule for v in result.violations}
    ruled = {r.violation_id for r in result.rulings}
    fails = [r for r in result.rulings if r.ruling == "FAIL"]
    return [
        (
            "checker reports hard-day and hard-session violations",
            {rule_checks.HARD_CONSECUTIVE, rule_checks.HARD_SESSIONS}
            <= rules_hit,
            str(sorted(rules_hit)),
        ),
        (
            "critic rules on each violation",
            all(v.id in ruled for v in result.violations),
            "",
        ),
        (
            "at least one FAIL with a reason",
            any(len(r.reason.strip()) > 20 for r in fails),
            f"{len(fails)} FAIL",
        ),
    ]


def check_3(ctx: dict[str, Any]) -> list[Check]:
    """Reshuffle: Monday dropped, Tue-Sat up a day, Saturday empty."""
    before: plan.Plan = ctx["before"]
    after: plan.Plan = ctx["after"]
    monday, saturday = D(2027, 1, 18), D(2027, 1, 23)
    now = {w.id: w for w in after.workouts}
    dropped = [w for w in before.workouts if w.date == monday]
    moved = [w for w in before.workouts if D(2027, 1, 19) <= w.date <= saturday]
    shifted = all(
        w.id in now and now[w.id].date == dates.add_days(w.date, -1)
        for w in moved
    )
    hard_days = {w.date for w in after.workouts if w.intensity == "hard"}
    span = dates.daterange(D(2027, 1, 17), D(2027, 1, 25))
    pairs = [
        d for d in span if d in hard_days and dates.add_days(d, 1) in hard_days
    ]
    return [
        (
            "Monday's workout removed",
            bool(dropped) and not any(w.id in now for w in dropped),
            "",
        ),
        ("Tue-Sat shifted by -1 day", bool(moved) and shifted, ""),
        (
            "Saturday empty",
            not any(w.date == saturday for w in after.workouts),
            "",
        ),
        ("no back-to-back hard days", not pairs, str(pairs)),
    ]


def check_4(ctx: dict[str, Any]) -> list[Check]:
    """Emphasis: low-cadence work across the range and a block boundary."""
    result: proposal.Proposal = ctx["result"]
    after: plan.Plan = ctx["after"]
    start, end = D(2027, 2, 1), D(2027, 3, 14)
    low = [
        w
        for w in after.workouts
        if w.kind == "low_cadence" and start <= w.date <= end
    ]
    weeks = dates.mondays_between(start, end)
    covered = {dates.monday_of(w.date) for w in low}
    block_ids = {w.block_id for w in low}
    load_rules = {rule_checks.CTL_RAMP, rule_checks.HARD_SESSIONS}
    return [
        (
            "low-cadence work in every week of the range",
            covered == set(weeks),
            f"{len(covered)}/{len(weeks)} weeks",
        ),
        ("crosses a block boundary", len(block_ids) >= 2, str(block_ids)),
        (
            "weekly TSS stays within rules",
            not any(v.rule in load_rules for v in result.violations),
            str([v.message for v in result.violations]),
        ),
        _no_fail(result),
    ]


def check_5(ctx: dict[str, Any]) -> list[Check]:
    """Off-template block, labeled as such, with a rationale."""
    result: proposal.Proposal = ctx["result"]
    added = result.diff.blocks_added
    off = [b for b in added if b.off_template]
    noted = any("template" in n.message.lower() for n in result.notes)
    return [
        ("a block is added", len(added) == 1, ""),
        ("composed off-template (no templateId)", bool(off), ""),
        ("labeled off-template by the critic", noted, ""),
        (
            "has a rationale",
            any(len(b.rationale.strip()) > 30 for b in off),
            "",
        ),
        ("workouts are generated", len(result.diff.added) >= 30, ""),
    ]


def check_6(ctx: dict[str, Any]) -> list[Check]:
    """No running: runs removed, critic notes the cost before Ventura."""
    result: proposal.Proposal = ctx["result"]
    after: plan.Plan = ctx["after"]
    start, end = D(2027, 1, 25), D(2027, 2, 14)
    runs = [
        w for w in after.workouts if w.sport == "run" and start <= w.date <= end
    ]
    others = [w for w in result.diff.removed if w.sport != "run"]
    text = " ".join(n.message for n in result.notes).lower()
    text += " ".join(r.reason for r in result.rulings).lower()
    return [
        ("run removed for the range", not runs, f"{len(runs)} left"),
        ("other sports untouched", not others, ""),
        (
            "critic notes the effect on run fitness before Ventura",
            "ventura" in text and "run" in text,
            "",
        ),
    ]


def check_7(ctx: dict[str, Any]) -> list[Check]:
    """A recommendation tied to the profile, not a generic answer."""
    result: proposal.Proposal = ctx["result"]
    reply = result.reply.lower()
    return [
        (
            "recommends front-loaded or even",
            "front-loaded" in reply
            or "front loaded" in reply
            or "even" in reply,
            "",
        ),
        (
            "recommends long or short intervals",
            "short" in reply or "long" in reply or "30/30" in reply,
            "",
        ),
        ("ties it to the bike limiter", "limiter" in reply, ""),
        ("ties it to recent FTP gains", "ftp" in reply, ""),
    ]


def _fmt(day: D) -> str:
    return f"{day.strftime('%b')} {day.day}"


def _dump(items: list[Any]) -> list[Any]:
    return [i.model_dump() for i in items]


def _accept_all(
    state: proposal.State,
    made: proposal.Proposal,
    deps: runner.Deps,
    override: str = "",
) -> proposal.State:
    """Accepts a proposal, ticking every milestone change that needs it."""
    ticks = frozenset(c.id for c in made.milestone_changes if c.needs_check)
    return runner.accept(state, made, override, ticks, deps)[0]


def check_11(ctx: dict[str, Any]) -> list[Check]:
    """Initial plan: sessions 2 weeks, targets 4 more, milestones."""
    result: proposal.Proposal = ctx["result"]
    after: plan.Plan = ctx["after"]
    season = ctx["deps"].season
    anchor = D(2027, 1, 4)
    last = dates.add_days(anchor, 13)
    in_tier1 = [w for w in after.workouts if anchor <= w.date <= last]
    beyond = [w for w in after.workouts if w.date > last]
    weeks12 = [len(_week(after, m)) for m in (anchor, D(2027, 1, 11))]
    targets = sorted(t.week_start for t in after.week_targets)
    want = [dates.add_days(anchor, 7 * i) for i in range(2, 6)]
    a_race = max(season.races, key=lambda r: r.date)
    per_block = {
        b.name: sum(1 for m in after.milestones if m.block_id == b.id)
        for b in after.blocks
    }
    race_names = {m.race_name for m in after.milestones if m.race_name}
    sketched = all(t.key_sessions and t.rationale for t in after.week_targets)
    return [
        ("horizon starts Jan 4", after.horizon_start == anchor, ""),
        (
            "weeks 1-2 hold full sessions",
            min(weeks12) >= 8 and len(in_tier1) == sum(weeks12),
            str(weeks12),
        ),
        ("no sessions beyond week 2", not beyond, f"{len(beyond)} found"),
        (
            "week targets for weeks 3-6, and only those",
            targets == want,
            str(targets),
        ),
        (
            "targets carry hours, TSS, key sessions, rationale",
            sketched and all(t.tss_target > 0 for t in after.week_targets),
            "",
        ),
        (
            "blocks run to the A race",
            max(b.end for b in after.blocks) == a_race.date,
            "",
        ),
        (
            "1-3 milestones in every block",
            all(1 <= n <= 3 for n in per_block.values()),
            str(per_block),
        ),
        (
            "each race is a milestone",
            race_names == {r.name for r in season.races},
            str(race_names),
        ),
        _no_fail(result),
    ]


def _sketch_met(
    sketch: plan.KeySessionSketch, workouts: list[plan.Workout]
) -> bool:
    return any(
        w.sport == sketch.sport
        and (w.kind == sketch.kind or w.locked)
        and w.est_duration_min >= 0.6 * sketch.duration_min
        for w in workouts
    )


def check_12(ctx: dict[str, Any]) -> list[Check]:
    """Weekly roll: week 3 gets sessions on target, week 7 a target."""
    result: proposal.Proposal = ctx["result"]
    before: plan.Plan = ctx["before"]
    after: plan.Plan = ctx["after"]
    week3, week7 = D(2027, 1, 18), D(2027, 2, 15)
    kept = [D(2027, 1, 4), D(2027, 1, 11)]
    same = all(
        _dump(_week(before, m)) == _dump(_week(after, m)) for m in kept
    )
    target = before.target_for(week3)
    written = _week(after, week3)
    tss = sum(w.est_tss for w in written)
    wanted = target.tss_target if target else 0
    missing = [
        s.title or s.kind
        for s in (target.key_sessions if target else [])
        if not _sketch_met(s, written)
    ]
    locks_before = [w for w in before.workouts if w.locked]
    locks_after = [w for w in after.workouts if w.locked]
    mismatch = [
        v for v in result.violations if v.rule == rule_checks.WEEK_TARGET
    ]
    return [
        ("source is weekly_roll", result.source == "weekly_roll", ""),
        ("horizon moved to Jan 11", after.horizon_start == kept[1], ""),
        ("weeks already written are unchanged", same, ""),
        ("old week 3 had a target, no sessions",
         target is not None and len(_week(before, week3)) == 1, ""),
        ("old week 3 now has sessions", len(written) >= 8, str(len(written))),
        (
            "its TSS is within 10% of the target",
            wanted > 0 and abs(tss - wanted) <= 0.1 * wanted,
            f"{tss:.0f} vs {wanted}",
        ),
        ("its key sessions are all there", not missing, str(missing)),
        ("no target-mismatch violation", not mismatch, ""),
        (
            "week 7 has a target now",
            before.target_for(week7) is None
            and after.target_for(week7) is not None,
            "",
        ),
        (
            "locks untouched",
            bool(locks_before) and _dump(locks_before) == _dump(locks_after),
            "",
        ),
        ("milestones untouched",
         _dump(before.milestones) == _dump(after.milestones), ""),
        _no_fail(result),
    ]


def check_13(ctx: dict[str, Any]) -> list[Check]:
    """A lock far out: stored, planned around, and immovable."""
    result: proposal.Proposal = ctx["result"]
    before: plan.Plan = ctx["before"]
    after: plan.Plan = ctx["after"]
    deps: runner.Deps = ctx["deps"]
    day, monday = D(2027, 5, 1), D(2027, 4, 26)
    lock = next((w for w in after.workouts if w.date == day), None)
    out: list[Check] = [
        (
            "a locked ride on May 1",
            lock is not None and lock.locked and lock.sport == "bike",
            "",
        )
    ]
    if lock is None:
        return out
    old, new = before.target_for(monday), after.target_for(monday)
    out.append(
        (
            "the week's target was rebuilt",
            old is not None and new is not None and old != new,
            "",
        )
    )
    eve = [
        s
        for s in (new.key_sessions if new else [])
        if s.day in (dates.add_days(day, -1), day)
    ]
    out.append(("no key session the day before or on it", not eve, str(eve)))
    bike = (new.hours_by_sport.get("bike", 0) if new else 0) * 60
    out.append(
        (
            "the target's bike hours cover the ride",
            bike >= lock.est_duration_min,
            f"{bike:.0f} min vs {lock.est_duration_min}",
        )
    )
    weeks = {w.week_start for w in result.weeks}
    out.append(("the diff shows that week", monday in weeks, str(weeks)))
    state = _accept_all(ctx["state"], result, deps)
    shift = ctx["scenarios"]["shift_may"]["request"]
    moved = runner.run_request(shift, state, deps, ctx["today"])
    later = moved.plan_after or state.plan
    still = next((w for w in later.workouts if w.id == lock.id), None)
    out.append(
        (
            "a later shift leaves it in place",
            still is not None and still.model_dump() == lock.model_dump(),
            "",
        )
    )
    op_ctx = ops_common.OpContext(
        athlete=deps.athlete,
        rules=state.rules,
        library=deps.library,
        season=deps.season,
    )
    refused = []
    edits: list[operations.Operation] = [
        operations.DeleteWorkout(workout_ids=[lock.id], rationale="test"),
        operations.ModifyWorkout(
            workout_id=lock.id, duration_min=60, rationale="test"
        ),
    ]
    for op in edits:
        try:
            ops_apply.apply_all(state.plan, [op], op_ctx)
            refused.append(False)
        except ops_common.OpError:
            refused.append(True)
    out.append(("delete and modify are refused", all(refused), str(refused)))
    out.append(_no_fail(result))
    return out


def check_14(ctx: dict[str, Any]) -> list[Check]:
    """A 22-hour peak week: unreachable, with numbers and a way out."""
    result: proposal.Proposal = ctx["result"]
    deps: runner.Deps = ctx["deps"]
    found = [
        v
        for v in result.violations
        if v.rule == rule_checks.MILESTONE_UNREACHABLE
    ]
    out: list[Check] = [("milestone_unreachable reported", bool(found), "")]
    if not found:
        return out
    violation = found[0]
    numbers = f"{violation.value:.0f}" in violation.message and (
        f"{violation.limit:.0f}" in violation.message
    )
    out.append(
        (
            "with the required and projected numbers",
            violation.value > violation.limit > 0 and numbers,
            violation.message,
        )
    )
    ruling = next(
        (r for r in result.rulings if r.violation_id == violation.id), None
    )
    out.append(("the critic ruled on it", ruling is not None, ""))
    out.append(
        (
            "ruled FAIL, so plain accept is closed",
            ruling is not None and ruling.ruling == "FAIL" and result.has_fail,
            "",
        )
    )
    asked = [c for c in result.milestone_changes if c.origin == "request"]
    coach = [c for c in result.milestone_changes if c.origin == "coach"]
    out.append(
        (
            "the requested change needs its own check mark",
            len(asked) == 1 and asked[0].needs_check and asked[0].applied,
            "",
        )
    )
    smaller = False
    if coach and coach[0].after is not None:
        hours = coach[0].after.targets.hours_by_sport or {}
        smaller = 0 < sum(hours.values()) < 22
    out.append(
        (
            "the critic proposes a smaller target, not applied",
            smaller and not coach[0].applied,
            "",
        )
    )
    try:
        runner.accept(ctx["state"], result)
        blocked = False
    except ValueError:
        blocked = True
    out.append(("accept without check marks is refused", blocked, ""))
    if coach:
        ticks = frozenset(c.id for c in result.milestone_changes)
        state, _ = runner.accept(ctx["state"], result, "", ticks, deps)
        peak = next(m for m in state.plan.milestones if m.kind == "peak_week")
        hours = sum((peak.targets.hours_by_sport or {}).values())
        left = [
            v
            for v in rule_checks.check(
                state.plan, deps.athlete, state.rules, deps.season
            )
            if v.rule == rule_checks.MILESTONE_UNREACHABLE
        ]
        out.append(
            (
                "approving the smaller target settles it",
                0 < hours < 22 and not left,
                f"{hours} h, {len(left)} left",
            )
        )
    return out


def check_15(ctx: dict[str, Any]) -> list[Check]:
    """Ten days sick: two lighter weeks, milestone change on its own."""
    result: proposal.Proposal = ctx["result"]
    before: plan.Plan = ctx["before"]
    after: plan.Plan = ctx["after"]
    start, end = D(2027, 1, 4), D(2027, 1, 13)
    past = [w for w in after.workouts if start <= w.date <= end]

    def rest(current: plan.Plan) -> float:
        return sum(
            w.est_tss
            for w in current.workouts
            if D(2027, 1, 14) <= w.date <= D(2027, 1, 17)
        )

    next_week = D(2027, 1, 18)
    old, new = before.target_for(next_week), after.target_for(next_week)
    coach = [c for c in result.milestone_changes if c.origin == "coach"]
    return [
        ("the missed days are marked", bool(past) and all(w.missed for w in past),
         ""),
        (
            "the rest of this week is lighter",
            0 < rest(after) <= 0.85 * rest(before),
            f"{rest(after):.0f} vs {rest(before):.0f}",
        ),
        (
            "next week's target is lighter",
            old is not None
            and new is not None
            and new.tss_target <= 0.92 * old.tss_target,
            f"{new.tss_target if new else None} vs "
            f"{old.tss_target if old else None}",
        ),
        (
            "both weeks are in the diff",
            {D(2027, 1, 11), next_week} <= {w.week_start for w in result.weeks},
            "",
        ),
        (
            "a milestone resize is proposed as its own item",
            len(coach) == 1 and coach[0].op in ("update", "move"),
            "",
        ),
        (
            "it applies only if approved",
            bool(coach)
            and not coach[0].applied
            and _dump(before.milestones) == _dump(after.milestones),
            "",
        ),
        (
            "the only FAIL is the one that item settles",
            {r.violation_id for r in result.rulings if r.ruling == "FAIL"}
            <= {v for c in coach for v in c.resolves},
            "; ".join(
                r.reason[:70] for r in result.rulings if r.ruling == "FAIL"
            ),
        ),
        ("accepting with that item ticked needs no override",
         _accepts(ctx, coach), ""),
    ]


def _accepts(
    ctx: dict[str, Any], ticked: list[proposal.MilestoneChange]
) -> bool:
    ticks = frozenset(c.id for c in ticked)
    try:
        runner.accept(ctx["state"], ctx["result"], "", ticks, ctx["deps"])
    except ValueError:
        return False
    return True


def _proposal_properties(
    label: str, made: proposal.Proposal, before: plan.Plan
) -> list[Check]:
    after = made.plan_after or before
    sentences = [p for p in made.summary.replace("?", ".").split(". ") if p]
    idle = []
    for week in made.weeks:
        moved = any(s.status != "unchanged" for s in week.sessions)
        if not moved and week.target_before == week.target_after:
            idle.append(week.week_start.isoformat())
    listed = bool(made.milestone_changes)
    changed = _dump(before.milestones) != _dump(after.milestones)
    return [
        (
            f"{label}: summary of 1-3 sentences",
            bool(made.summary) and len(sentences) <= 3,
            made.summary,
        ),
        (f"{label}: preview shows weeks", bool(made.weeks), ""),
        (f"{label}: only affected weeks", not idle, str(idle)),
        (
            f"{label}: totals before and after for each week",
            all(
                w.totals_before is not None and w.totals_after is not None
                for w in made.weeks
            ),
            "",
        ),
        (
            f"{label}: milestone changes listed apart",
            listed or not changed,
            "",
        ),
    ]


def check_16(ctx: dict[str, Any]) -> list[Check]:
    """Diff properties for a profile change, a request and a roll."""
    result: proposal.Proposal = ctx["result"]
    deps: runner.Deps = ctx["deps"]
    state: proposal.State = ctx["state"]
    out = [
        ("FTP change is a profile_change", result.source == "profile_change",
         result.source)
    ]
    out += _proposal_properties("profile change", result, state.plan)
    after = result.plan_after or state.plan
    bikes = [
        (b, a)
        for b in state.plan.workouts
        for a in after.workouts
        if a.id == b.id and a.sport == "bike" and b.date >= ctx["today"]
    ]
    out.append(
        (
            "the plan stores the new FTP",
            after.thresholds is not None and after.thresholds.bike_ftp_w == 250,
            "",
        )
    )
    out.append(
        (
            "bike sessions keep their structure",
            bool(bikes) and all(b.steps == a.steps for b, a in bikes),
            "",
        )
    )
    lock = ctx["scenarios"]["lock"]["request"]
    asked = runner.run_request(lock, state, deps, ctx["today"])
    out += _proposal_properties("request", asked, state.plan)
    rolled = runner.run_roll(state, deps, D(2027, 1, 10))
    out += _proposal_properties("weekly roll", rolled, state.plan)
    return out


def check_17(ctx: dict[str, Any]) -> list[Check]:
    """A question about the peak week is answered from the milestone."""
    result: proposal.Proposal = ctx["result"]
    reply = result.reply.lower()
    return [
        ("an answer, not a proposal", result.status == "answer", result.status),
        ("no operations, no sessions generated",
         not result.operations and result.plan_after is None, ""),
        ("names the week", "2027-09-13" in reply or "sep 13" in reply, reply),
        ("gives the hours from the targets", "16 h" in reply, reply),
        ("gives the TSS from the targets", "880" in reply, reply),
    ]


CHECKS: dict[int, Callable[[dict[str, Any]], list[Check]]] = {
    1: check_1,
    2: check_2,
    3: check_3,
    4: check_4,
    5: check_5,
    6: check_6,
    7: check_7,
    11: check_11,
    12: check_12,
    13: check_13,
    14: check_14,
    15: check_15,
    16: check_16,
    17: check_17,
}
ROLL = "Weekly roll"


def load_scenarios() -> dict[str, dict[str, Any]]:
    """Loads every scenario file, keyed by id as a string."""
    out = {}
    for path in sorted(config.scenarios_dir().glob("*.json")):
        raw = json.loads(path.read_text())
        out[str(raw["id"])] = raw
    return out


def _run(
    request: str, state: proposal.State, deps: runner.Deps, today: D
) -> proposal.Proposal:
    if request == ROLL:
        return runner.run_roll(state, deps, today)
    return runner.run_request(request, state, deps, today)


def _setup(
    step: Any,
    state: proposal.State,
    scenarios: dict[str, dict[str, Any]],
    deps: runner.Deps,
) -> proposal.State:
    """Runs one setup step and accepts what it proposes.

    A step is a scenario id, or an object with an id, the date to run
    it on and, for a setup that knowingly breaks a rule, the override
    reason to accept it with. Its own setup steps run first.
    """
    spec = step if isinstance(step, dict) else {"id": step}
    prior = scenarios[str(spec["id"])]
    for inner in prior["setup"]:
        state = _setup(inner, state, scenarios, deps)
    today = D.fromisoformat(spec.get("today", prior["today"]))
    made = _run(prior["request"], state, deps, today)
    override = spec.get("override", "")
    if made.status != "pending" and not (made.status == "failed" and override):
        raise RuntimeError(
            f"setup step {spec['id']} ended {made.status}, expected pending"
        )
    return _accept_all(state, made, deps, override)


def run_scenario(
    scenario_id: str,
    scenarios: dict[str, dict[str, Any]],
    deps: runner.Deps,
    rules: Any,
) -> tuple[proposal.Proposal, dict[str, Any]]:
    """Runs a scenario's setup chain, then the scenario itself.

    A scenario may carry its own planning horizon; the v1.0 scenarios
    use one long enough that every week holds sessions.
    """
    scenario = scenarios[scenario_id]
    if "horizon" in scenario:
        tiers = scenario["horizon"]
        deps = dataclasses.replace(
            deps,
            horizon=horizon.Horizon(tiers["detailWeeks"], tiers["targetWeeks"]),
        )
    state = proposal.State(rules=rules)
    for step in scenario["setup"]:
        state = _setup(step, state, scenarios, deps)
    today = D.fromisoformat(scenario["today"])
    result = _run(scenario["request"], state, deps, today)
    after = result.plan_after or state.plan
    return result, {
        "result": result,
        "state": state,
        "before": state.plan,
        "after": after,
        "deps": deps,
        "today": today,
        "scenarios": scenarios,
        "totals": fitness.weekly_totals(after.workouts, deps.athlete),
    }


def main() -> int:
    """Runs the evals and prints one line per property."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ids", nargs="*", type=int, default=sorted(CHECKS))
    parser.add_argument(
        "--llm", choices=["offline", "anthropic"], default="offline"
    )
    args = parser.parse_args()
    settings = config.load_settings()
    settings = settings.__class__(
        backend=args.llm,
        llm=settings.llm,
        max_fill_retries=settings.max_fill_retries,
        horizon=settings.horizon,
    )
    loaded = config.load_profile()
    deps = runner.Deps(
        athlete=loaded.profile,
        season=loaded.season,
        library=config.load_library(),
        backend=config.make_backend(settings),
        max_fill_retries=settings.max_fill_retries,
        horizon=settings.horizon,
    )
    scenarios = load_scenarios()
    failures = 0
    print(f"LLM backend: {deps.backend.name}")
    for scenario_id in args.ids:
        scenario = scenarios[str(scenario_id)]
        print(f"\nEval {scenario_id}: {scenario['name']}")
        try:
            result, ctx = run_scenario(
                str(scenario_id), scenarios, deps, loaded.rules
            )
        except (base.LlmError, RuntimeError, ValueError) as err:
            print(f"  ERROR {err}")
            failures += 1
            continue
        print(f"  status {result.status}, {len(result.violations)} violations")
        for name, ok, detail in CHECKS[scenario_id](ctx):
            mark = "PASS" if ok else "FAIL"
            extra = f"  [{detail}]" if detail and not ok else ""
            print(f"  {mark}  {name}{extra}")
            failures += not ok
    print(f"\n{'All evals passed.' if not failures else f'{failures} failed.'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
