import dataclasses
import datetime

import pytest

from coach import config, horizon, library
from coach.llm import offline
from coach.models import plan, profile, proposal
from coach.ops import common as ops_common
from coach.pipeline import runner

D = datetime.date
# v1.0 behaviour: every week holds sessions.
FULL_DETAIL = horizon.Horizon(detail_weeks=60, target_weeks=60)


@pytest.fixture(scope="session")
def loaded() -> profile.ProfileFile:
    return config.load_profile()


@pytest.fixture(scope="session")
def lib() -> library.Library:
    return config.load_library()


@pytest.fixture()
def ctx(loaded, lib) -> ops_common.OpContext:
    return ops_common.OpContext(
        athlete=loaded.profile,
        rules=loaded.rules,
        library=lib,
        season=loaded.season,
    )


@pytest.fixture()
def deps(loaded, lib) -> runner.Deps:
    return runner.Deps(
        athlete=loaded.profile,
        season=loaded.season,
        library=lib,
        backend=offline.OfflineBackend(config.load_scripts()),
        horizon=FULL_DETAIL,
    )


@pytest.fixture()
def tiered(deps) -> runner.Deps:
    """Deps with the v1.1 horizon: 2 weeks of sessions, 4 of targets."""
    return dataclasses.replace(deps, horizon=horizon.Horizon())


@pytest.fixture()
def seed_plan() -> plan.Plan:
    path = config.data_dir() / "seed_plan.json"
    return plan.Plan.model_validate_json(path.read_text())


@pytest.fixture()
def state(loaded, seed_plan) -> proposal.State:
    return proposal.State(plan=seed_plan, rules=loaded.rules)


def make_workout(ctx, library_id: str, day: D, **kwargs) -> plan.Workout:
    return library.instantiate(
        ctx.library.workouts[library_id],
        day,
        ctx.athlete,
        ctx.rules,
        **kwargs,
    )


SEASON = "Build my plan for the 2027 season."


@pytest.fixture()
def season_state(tiered, loaded) -> proposal.State:
    """The 2027 season in tiers, built on 2026-12-28 and accepted."""
    state = proposal.State(rules=loaded.rules)
    made = runner.run_request(SEASON, state, tiered, D(2026, 12, 28))
    assert made.status == "pending"
    return runner.accept(state, made, deps=tiered)[0]
