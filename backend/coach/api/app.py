"""The FastAPI app. JSON over HTTP, run locally."""

import functools

import fastapi

from coach import config
from coach.api import service as service_lib
from coach.llm import base
from coach.models import proposal, views
from coach.ops import common as ops_common
from coach.pipeline import runner
from coach.storage import db

app = fastapi.FastAPI(title="AI Triathlon Coach", version="1.0.0")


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
    )
    return service_lib.CoachService(db.Store(config.db_url()), deps)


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
    return service.plan_view(config.today())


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


@app.post("/api/proposals/{proposal_id}/accept", operation_id="acceptProposal")
def accept_proposal(
    proposal_id: str,
    body: views.AcceptBody,
    service: service_lib.CoachService = Service,
) -> proposal.Proposal:
    """Accepts a proposal, with an override reason if a FAIL stands."""
    try:
        return service.accept(proposal_id, body.override_reason)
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
