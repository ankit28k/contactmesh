"""API routes for Change Plans, Live SQLite Dry-Runs, State Transitions, and Demo Reset."""

from fastapi import APIRouter, Header, HTTPException, Request, Response, status

from backend.models import ChangePlanCreate, PlanTransitionRequest
from backend.seed_data import seed_database
from backend.services import ConflictError, NotFoundError, ValidationError

router = APIRouter(prefix="/api/plans", tags=["plans"])


@router.get("")
def list_plans(request: Request, app_id: str | None = None) -> dict:
    return {"plans": request.app.state.service.list_plans(app_id=app_id)}


@router.get("/{plan_id}")
def get_plan(plan_id: str, request: Request) -> dict:
    try:
        return {"plan": request.app.state.service.get_plan(plan_id)}
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("", status_code=status.HTTP_201_CREATED)
def create_plan(
    payload: ChangePlanCreate,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict:
    settings = request.app.state.settings
    if len(payload.proposed_changes) > settings.max_changes_per_plan:
        raise HTTPException(
            status_code=400,
            detail=f"Plan exceeds maximum of {settings.max_changes_per_plan} proposed changes.",
        )

    service = request.app.state.service
    try:
        plan, replayed = service.create_and_analyze_plan(
            app_id=payload.app_id,
            title=payload.title,
            prompt_intent=payload.prompt_intent,
            proposing_agent=payload.proposing_agent,
            base_snapshot_version=payload.base_snapshot_version,
            proposed_changes=[c.model_dump() for c in payload.proposed_changes],
            idempotency_key=idempotency_key,
        )
        if replayed:
            response.status_code = status.HTTP_200_OK
            response.headers["X-Idempotent-Replay"] = "true"
        return {"plan": plan, "idempotent_replay": replayed}
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{plan_id}/dry-run")
def run_plan_dry_run(plan_id: str, request: Request) -> dict:
    """Execute live ephemeral :memory: SQLite migration dry-run against realistic seeded rows."""
    try:
        plan = request.app.state.service.run_dry_run_for_plan(plan_id=plan_id)
        return {"plan": plan, "dry_run_result": plan["dry_run_result"]}
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{plan_id}/transition")
def transition_plan(plan_id: str, payload: PlanTransitionRequest, request: Request) -> dict:
    try:
        plan = request.app.state.service.transition_plan(
            plan_id=plan_id,
            target_status=payload.target_status,
            actor=payload.actor,
            note=payload.note,
            expected_snapshot_version=payload.expected_snapshot_version,
        )
        return {"plan": plan}
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/demo/reset")
def reset_demo_data(request: Request) -> dict:
    summary = seed_database(request.app.state.db, request.app.state.service, force_reset=True)
    return {"status": "reset_complete", "seeded": summary}
