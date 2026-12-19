import datetime

import pytest

from coach import config, library
from coach.llm import offline
from coach.models import plan, profile, proposal
from coach.ops import common as ops_common
from coach.pipeline import runner

D = datetime.date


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
    )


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
