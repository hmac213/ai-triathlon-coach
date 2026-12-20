"""Application service: glues storage, pipeline and views together."""

import datetime
import threading

from coach import blocks, config, dates, horizon, render
from coach.load import fitness, stress
from coach.models import common, plan, profile, proposal, views
from coach.pipeline import runner
from coach.storage import db


class NotFoundError(LookupError):
    """A workout or proposal id does not exist."""


class CoachService:
    """Everything the API routes call."""

    def __init__(
        self,
        store: db.Store,
        deps: runner.Deps,
        settings: config.Settings | None = None,
    ) -> None:
        """Initializes the service.

        Args:
            store: The database.
            deps: Profile, season, library, LLM backend, horizon.
            settings: Roll schedule; the defaults when absent.
        """
        self._store = store
        self._deps = deps
        self._default_rules = config.load_profile().rules
        self._weekday = settings.roll_weekday if settings else 6
        self._hour = settings.roll_hour if settings else 18
        self._lock = threading.Lock()

    def state(self) -> proposal.State:
        """Returns the stored state, or an empty plan.

        A plan stored before the horizon existed (v1.0) is converted
        to tiers on first read.
        """
        stored = self._store.get_state()
        if stored is None:
            return proposal.State(rules=self._default_rules)
        current = stored.plan
        if current.horizon_start is None and current.workouts:
            stored = stored.model_copy(update={"plan": self._tiered(current)})
            self._store.set_state(stored)
        return stored

    def _tiered(self, current: plan.Plan) -> plan.Plan:
        anchor = horizon.anchor_for(current, config.today())
        return horizon.convert(
            current, anchor, self._deps.horizon, self._deps.season
        )

    def roll_due(self, now: datetime.datetime) -> bool:
        """Returns whether the weekly roll should run now."""
        return runner.roll_due(
            self.state().plan, now, self._weekday, self._hour
        )

    def plan_view(
        self, today: datetime.date, now: datetime.datetime | None = None
    ) -> views.PlanView:
        """Builds the calendar: every week of the season with totals."""
        state = self.state()
        current = state.plan.normalized()
        season = self._deps.season
        athlete = horizon.effective_athlete(self._deps.athlete, current)
        hz = self._deps.horizon
        anchor = horizon.anchor_for(current, today)
        totals = fitness.plan_totals(current, athlete)
        targets = horizon.planning_targets(current)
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
            target = targets.get(monday)
            sketches = target.key_sessions if target else []
            marks = [m for m in current.milestones if m.week_start == monday]
            days = [
                views.DayView(
                    date=day,
                    workouts=[_chip(w) for w in by_day.get(day, [])],
                    races=[r for r in season.races if r.date == day],
                    sketches=[k for k in sketches if k.day == day],
                    milestones=[
                        m for m in marks if m.day == day and m.race_name is None
                    ],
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
                    tier=horizon.tier(monday, anchor, hz),
                    week_type=horizon.week_type(current, monday, season)
                    if block
                    else None,
                    target=target,
                    milestones=[m for m in marks if m.day is None],
                )
            )
        waiting = self._store.pending_proposals()
        fingerprint = runner.state_hash(state)
        fresh = [p for p in waiting if p.base_hash == fingerprint]
        moment = now or datetime.datetime.combine(
            today, datetime.datetime.now().time()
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
            milestones=current.milestones,
            horizon_start=anchor,
            detail_weeks=hz.detail_weeks,
            target_weeks=hz.target_weeks,
            roll_due=runner.roll_due(
                current, moment, self._weekday, self._hour
            ),
            pending_proposal_id=fresh[-1].id if fresh else None,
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
        athlete = horizon.effective_athlete(self._deps.athlete, current)
        return detail(workout, current, athlete, self.state().rules)

    def submit(self, text: str, today: datetime.date) -> proposal.Proposal:
        """Runs the pipeline for a request and stores the proposal."""
        with self._lock:
            result = runner.run_request(text, self.state(), self._deps, today)
            self._store.save_proposal(result)
        return result

    def roll(self, today: datetime.date) -> proposal.Proposal:
        """Runs the weekly roll and stores the proposal."""
        with self._lock:
            result = runner.run_roll(self.state(), self._deps, today)
            self._store.save_proposal(result)
        return result

    def auto_roll(self, now: datetime.datetime) -> proposal.Proposal | None:
        """Runs the roll if it is due and none is already waiting."""
        if not self.roll_due(now):
            return None
        fingerprint = runner.state_hash(self.state())
        for item in self._store.pending_proposals():
            if item.source == "weekly_roll" and item.base_hash == fingerprint:
                return None
        return self.roll(now.date())

    def find_proposal(self, proposal_id: str) -> proposal.Proposal:
        """Returns a stored proposal.

        Raises:
            NotFoundError: If the proposal does not exist.
        """
        found = self._store.get_proposal(proposal_id)
        if found is None:
            raise NotFoundError(f"no proposal {proposal_id}")
        return found

    def accept(
        self,
        proposal_id: str,
        override_reason: str,
        approved: list[str] | None = None,
    ) -> proposal.Proposal:
        """Accepts a proposal and appends the patch to the history.

        Raises:
            NotFoundError: If the proposal does not exist.
            ValueError: If it cannot be accepted as asked, or the plan
                has changed since the proposal was made.
        """
        with self._lock:
            item = self.find_proposal(proposal_id)
            before = self.state()
            if item.base_hash and item.base_hash != runner.state_hash(before):
                raise ValueError(
                    "the plan has changed since this proposal was made; "
                    "ask again"
                )
            new_state, patch = runner.accept(
                before,
                item,
                override_reason,
                frozenset(approved or ()),
                self._deps,
            )
            self._store.set_state(new_state)
            self._store.add_patch(patch, before)
            item = item.model_copy(
                update={
                    "status": "accepted",
                    "rulings": patch.rulings,
                    "milestone_changes": patch.milestone_changes,
                }
            )
            self._store.save_proposal(item)
        return item

    def reject(self, proposal_id: str) -> proposal.Proposal:
        """Rejects a proposal; the plan is unchanged.

        Raises:
            NotFoundError: If the proposal does not exist.
        """
        item = self.find_proposal(proposal_id)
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
                proposal.State(
                    plan=self._tiered(seeded), rules=self._default_rules
                )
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
        locked=workout.locked,
        missed=workout.missed,
        milestone_id=workout.milestone_id,
    )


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
        steps=render.step_views(workout.steps, workout, athlete),
        bars=bars,
    )
