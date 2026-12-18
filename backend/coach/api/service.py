"""Application service: glues storage, pipeline and views together."""

import datetime

from coach import blocks, config, dates
from coach.load import fitness, stress, targets
from coach.models import common, plan, profile, proposal, views
from coach.pipeline import runner
from coach.storage import db


class NotFoundError(LookupError):
    """A workout or proposal id does not exist."""


class CoachService:
    """Everything the API routes call."""

    def __init__(self, store: db.Store, deps: runner.Deps) -> None:
        """Initializes the service.

        Args:
            store: The database.
            deps: Profile, season, library, LLM backend.
        """
        self._store = store
        self._deps = deps
        self._default_rules = config.load_profile().rules

    def state(self) -> proposal.State:
        """Returns the stored state, or an empty plan."""
        stored = self._store.get_state()
        if stored is not None:
            return stored
        return proposal.State(rules=self._default_rules)

    def plan_view(self, today: datetime.date) -> views.PlanView:
        """Builds the calendar: every week of the season with totals."""
        current = self.state().plan.normalized()
        athlete, season = self._deps.athlete, self._deps.season
        totals = fitness.weekly_totals(current.workouts, athlete)
        first = min([today, season.start, *(w.date for w in current.workouts)])
        last = max([season.end, *(w.date for w in current.workouts)])
        by_day: dict[datetime.date, list[plan.Workout]] = {}
        for workout in current.workouts:
            by_day.setdefault(workout.date, []).append(workout)
        weeks = []
        for monday in dates.mondays_between(first, last):
            block, pattern = blocks.pattern_on(current, monday)
            week = totals.get(monday)
            hours = week.hours if week else dict.fromkeys(common.SPORTS, 0.0)
            days = [
                views.DayView(
                    date=day,
                    workouts=[_chip(w) for w in by_day.get(day, [])],
                    races=[r for r in season.races if r.date == day],
                )
                for day in dates.week_dates(monday)
            ]
            weeks.append(
                views.WeekView(
                    week_start=monday,
                    days=days,
                    block_id=block.id if block else None,
                    block_name=block.name if block else None,
                    block_purpose=block.purpose if block else None,
                    pattern=pattern if block else None,
                    week_of_block=blocks.week_index(block, monday) + 1
                    if block
                    else None,
                    hours={s: round(h, 2) for s, h in hours.items()},
                    total_hours=round(sum(hours.values()), 1),
                    tss=round(week.tss) if week else 0,
                    hard_sessions=week.hard_sessions if week else 0,
                    ctl=round(week.ctl, 1) if week and week.ctl else None,
                    tsb=round(week.tsb, 1)
                    if week and week.tsb is not None
                    else None,
                    ctl_ramp=round(week.ctl_ramp, 1)
                    if week and week.ctl_ramp is not None
                    else None,
                    is_current=monday == dates.monday_of(today),
                )
            )
        return views.PlanView(
            today=today,
            athlete_name=athlete.name,
            thresholds=athlete.thresholds,
            season=season,
            blocks=current.blocks,
            weeks=weeks,
            can_undo=self._store.can_undo(),
            llm_backend=self._deps.backend.name,
        )

    def workout_detail(self, workout_id: str) -> views.WorkoutDetail:
        """Returns one workout with targets resolved for display.

        Raises:
            NotFoundError: If the workout does not exist.
        """
        current = self.state().plan
        workout = next(
            (w for w in current.workouts if w.id == workout_id), None
        )
        if workout is None:
            raise NotFoundError(f"no workout {workout_id}")
        return detail(workout, current, self._deps.athlete, self.state().rules)

    def submit(self, text: str, today: datetime.date) -> proposal.Proposal:
        """Runs the pipeline for a request and stores the proposal."""
        result = runner.run_request(text, self.state(), self._deps, today)
        self._store.save_proposal(result)
        return result

    def _proposal(self, proposal_id: str) -> proposal.Proposal:
        found = self._store.get_proposal(proposal_id)
        if found is None:
            raise NotFoundError(f"no proposal {proposal_id}")
        return found

    def accept(
        self, proposal_id: str, override_reason: str
    ) -> proposal.Proposal:
        """Accepts a proposal and appends the patch to the history.

        Raises:
            NotFoundError: If the proposal does not exist.
            ValueError: If it cannot be accepted as asked.
        """
        item = self._proposal(proposal_id)
        before = self.state()
        new_state, patch = runner.accept(before, item, override_reason)
        self._store.set_state(new_state)
        self._store.add_patch(patch, before)
        item = item.model_copy(
            update={"status": "accepted", "rulings": patch.rulings}
        )
        self._store.save_proposal(item)
        return item

    def reject(self, proposal_id: str) -> proposal.Proposal:
        """Rejects a proposal; the plan is unchanged.

        Raises:
            NotFoundError: If the proposal does not exist.
        """
        item = self._proposal(proposal_id)
        item = item.model_copy(update={"status": "rejected"})
        self._store.save_proposal(item)
        return item

    def undo(self) -> bool:
        """Reverts the last accepted patch. Returns False if none."""
        before = self._store.undo_last()
        if before is None:
            return False
        self._store.set_state(before)
        return True

    def history(self) -> views.HistoryView:
        """Returns the edit history, newest first."""
        return views.HistoryView(patches=self._store.patches())

    def reset(self, seed: bool) -> None:
        """Clears everything; optionally loads the seed plan."""
        self._store.clear()
        if seed:
            path = config.data_dir() / "seed_plan.json"
            seeded = plan.Plan.model_validate_json(path.read_text())
            self._store.set_state(
                proposal.State(plan=seeded, rules=self._default_rules)
            )


def _chip(workout: plan.Workout) -> views.WorkoutChip:
    return views.WorkoutChip(
        id=workout.id,
        sport=workout.sport,
        title=workout.title,
        est_duration_min=workout.est_duration_min,
        est_tss=workout.est_tss,
        is_key_session=workout.is_key_session,
        intensity=workout.intensity,
    )


def _step_views(
    steps: list[plan.Step],
    workout: plan.Workout,
    athlete: profile.AthleteProfile,
    depth: int,
) -> list[views.StepView]:
    out = []
    for step in steps:
        if isinstance(step, plan.RepeatStep):
            out.append(
                views.StepView(depth=depth, is_repeat=True, times=step.times)
            )
            out.extend(_step_views(step.steps, workout, athlete, depth + 1))
            continue
        cadence = None
        if step.cadence_rpm is not None:
            cadence = f"{step.cadence_rpm[0]}-{step.cadence_rpm[1]} rpm"
        out.append(
            views.StepView(
                depth=depth,
                length=targets.describe_length(
                    step, workout.sport, athlete.thresholds
                ),
                target=targets.resolve_target(
                    step.target, workout.sport, athlete
                ),
                cadence=cadence,
                note=step.note,
            )
        )
    return out


def detail(
    workout: plan.Workout,
    current: plan.Plan,
    athlete: profile.AthleteProfile,
    rules: profile.RuleConfig,
) -> views.WorkoutDetail:
    """Builds the detail view of a workout.

    Args:
        workout: The workout.
        current: The plan, to name the workout's block.
        athlete: The profile, for thresholds and display units.
        rules: Rule configuration, for what counts as hard.

    Returns:
        The workout, its steps with resolved targets, and its bars.
    """
    block = current.block_for(workout.date)
    limit = rules.hard_fraction.get(workout.sport, 2.0)
    bars = [
        views.BarView(
            duration_sec=round(
                stress.step_duration_sec(
                    step, workout.sport, athlete.thresholds
                )
            ),
            fraction=round(stress.target_fraction(step.target), 3),
            hard=stress.target_fraction(step.target) >= limit,
        )
        for step in stress.flatten(workout.steps)
    ]
    return views.WorkoutDetail(
        workout=workout,
        block_name=block.name if block else None,
        steps=_step_views(workout.steps, workout, athlete, 0),
        bars=bars,
    )
