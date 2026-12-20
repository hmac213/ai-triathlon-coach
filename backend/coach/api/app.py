"""The FastAPI app. JSON over HTTP, run locally."""

import asyncio
import contextlib
import datetime
import functools
import logging
from collections.abc import AsyncIterator

import fastapi

from coach import config
from coach.api import service as service_lib
from coach.llm import base
from coach.models import proposal, views
from coach.ops import common as ops_common
from coach.pipeline import runner
from coach.storage import db

_ROLL_CHECK_SEC = 60
_log = logging.getLogger(__name__)


@functools.cache
def get_service() -> service_lib.CoachService:
    """Builds the service once per process."""
    settings = config.load_settings()
    loaded = config.load_profile()
    deps = runner.Deps(
        athlete=loaded.profile,
        season=loaded.season,
        library=config.load_library(),
        backend=config.make_backend(settings),
        max_fill_retries=settings.max_fill_retries,
        horizon=settings.horizon,
    )
    return service_lib.CoachService(db.Store(config.db_url()), deps, settings)


def _now() -> datetime.datetime:
    """Returns the current time on the (possibly overridden) date."""
    clock = datetime.datetime.now().time()
    return datetime.datetime.combine(config.today(), clock)


async def _roll_loop() -> None:
    """Runs the weekly roll when it comes due, while the app is up."""
    while True:
        try:
            made = await asyncio.to_thread(get_service().auto_roll, _now())
            if made is not None:
                _log.info("weekly roll proposed: %s", made.id)
        except Exception:  # noqa: BLE001 - never let the loop die
            _log.exception("weekly roll failed; will retry")
            await asyncio.sleep(_ROLL_CHECK_SEC * 30)
        await asyncio.sleep(_ROLL_CHECK_SEC)


@contextlib.asynccontextmanager
async def _lifespan(api: fastapi.FastAPI) -> AsyncIterator[None]:
    del api
    task = None
    if config.load_settings().roll_auto:
        task = asyncio.create_task(_roll_loop())
    yield
    if task is not None:
        task.cancel()


app = fastapi.FastAPI(
    title="AI Triathlon Coach", version="1.1.0", lifespan=_lifespan
)


Service = fastapi.Depends(get_service)


@app.exception_handler(service_lib.NotFoundError)
def _not_found(
    request: fastapi.Request, err: service_lib.NotFoundError
) -> fastapi.responses.JSONResponse:
    del request
    return fastapi.responses.JSONResponse({"detail": str(err)}, 404)


@app.exception_handler(base.LlmError)
def _llm_error(
    request: fastapi.Request, err: base.LlmError
) -> fastapi.responses.JSONResponse:
    del request
    return fastapi.responses.JSONResponse({"detail": str(err)}, 503)


@app.exception_handler(ops_common.OpError)
def _op_error(
    request: fastapi.Request, err: ops_common.OpError
) -> fastapi.responses.JSONResponse:
    del request
    detail = f"The coach's operations could not be applied: {err}"
    return fastapi.responses.JSONResponse({"detail": detail}, 422)


@app.get("/api/plan", operation_id="getPlan")
def get_plan(
    service: service_lib.CoachService = Service,
) -> views.PlanView:
    """Returns the calendar for the whole season."""
    return service.plan_view(config.today(), _now())


@app.get("/api/workouts/{workout_id}", operation_id="getWorkout")
def get_workout(
    workout_id: str, service: service_lib.CoachService = Service
) -> views.WorkoutDetail:
    """Returns one workout with resolved targets."""
    return service.workout_detail(workout_id)


@app.post("/api/requests", operation_id="submitRequest")
def submit_request(
    body: views.RequestBody, service: service_lib.CoachService = Service
) -> proposal.Proposal:
    """Runs the pipeline for a plain-language request."""
    if not body.text.strip():
        raise fastapi.HTTPException(400, "the request is empty")
    return service.submit(body.text.strip(), config.today())


@app.post("/api/roll", operation_id="rollNow")
def roll_now(
    service: service_lib.CoachService = Service,
) -> proposal.Proposal:
    """Runs the weekly roll now and returns it as a proposal."""
    return service.roll(config.today())


@app.get("/api/proposals/{proposal_id}", operation_id="getProposal")
def get_proposal(
    proposal_id: str, service: service_lib.CoachService = Service
) -> proposal.Proposal:
    """Returns a stored proposal, e.g. a roll that ran on schedule."""
    return service.find_proposal(proposal_id)


@app.post("/api/proposals/{proposal_id}/accept", operation_id="acceptProposal")
def accept_proposal(
    proposal_id: str,
    body: views.AcceptBody,
    service: service_lib.CoachService = Service,
) -> proposal.Proposal:
    """Accepts a proposal, with an override reason if a FAIL stands."""
    try:
        return service.accept(
            proposal_id,
            body.override_reason,
            body.approved_milestone_changes,
        )
    except ValueError as err:
        raise fastapi.HTTPException(400, str(err)) from err


@app.post("/api/proposals/{proposal_id}/reject", operation_id="rejectProposal")
def reject_proposal(
    proposal_id: str, service: service_lib.CoachService = Service
) -> proposal.Proposal:
    """Rejects a proposal."""
    return service.reject(proposal_id)


@app.post("/api/undo", operation_id="undo")
def undo(service: service_lib.CoachService = Service) -> views.PlanView:
    """Reverts the last accepted patch."""
    if not service.undo():
        raise fastapi.HTTPException(400, "nothing to undo")
    return service.plan_view(config.today())


@app.get("/api/history", operation_id="getHistory")
def get_history(
    service: service_lib.CoachService = Service,
) -> views.HistoryView:
    """Returns the edit history: requests, rulings, overrides."""
    return service.history()


@app.post("/api/reset", operation_id="resetPlan")
def reset_plan(
    body: views.ResetBody, service: service_lib.CoachService = Service
) -> views.PlanView:
    """Clears the plan and history; optionally loads the seed plan."""
    service.reset(body.seed)
    return service.plan_view(config.today())
