"""Eval runner: each scenario is a request plus properties to check.

Properties are checked in code, never against exact workouts.

Usage (from `backend/`):
    uv run python ../evals/run.py                 # offline, all evals
    uv run python ../evals/run.py --llm anthropic 1 2
"""

import argparse
import datetime
import json
import sys
from collections.abc import Callable
from typing import Any

from coach import blocks, config, dates
from coach.llm import base
from coach.load import fitness
from coach.load import rules as rule_checks
from coach.models import plan, proposal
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


CHECKS: dict[int, Callable[[dict[str, Any]], list[Check]]] = {
    1: check_1,
    2: check_2,
    3: check_3,
    4: check_4,
    5: check_5,
    6: check_6,
    7: check_7,
}


def load_scenarios() -> dict[str, dict[str, Any]]:
    """Loads every scenario file, keyed by id as a string."""
    out = {}
    for path in sorted(config.scenarios_dir().glob("*.json")):
        raw = json.loads(path.read_text())
        out[str(raw["id"])] = raw
    return out


def run_scenario(
    scenario_id: str,
    scenarios: dict[str, dict[str, Any]],
    deps: runner.Deps,
    rules: Any,
) -> tuple[proposal.Proposal, dict[str, Any]]:
    """Runs a scenario's setup chain, then the scenario itself."""
    scenario = scenarios[scenario_id]
    state = proposal.State(rules=rules)
    for step in scenario["setup"]:
        prior = scenarios[str(step)]
        made = runner.run_request(
            prior["request"], state, deps, D.fromisoformat(prior["today"])
        )
        if made.status != "pending":
            raise RuntimeError(
                f"setup step {step} ended {made.status}, expected pending"
            )
        state, _ = runner.accept(state, made)
    result = runner.run_request(
        scenario["request"], state, deps, D.fromisoformat(scenario["today"])
    )
    after = result.plan_after or state.plan
    return result, {
        "result": result,
        "before": state.plan,
        "after": after,
        "deps": deps,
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
    )
    loaded = config.load_profile()
    deps = runner.Deps(
        athlete=loaded.profile,
        season=loaded.season,
        library=config.load_library(),
        backend=config.make_backend(settings),
        max_fill_retries=settings.max_fill_retries,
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
