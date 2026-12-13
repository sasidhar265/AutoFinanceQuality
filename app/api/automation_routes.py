"""HTTP coordination and evidence recording for the configured ReqnRoll project."""

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from filelock import Timeout

from app.agents.automation_execution_agent import AutomationExecutionAgent, AutomationExecutionError
from app.api.role_access import principal_role
from app.core.auth import SESSION_COOKIE, session_username
from app.core.config import Settings, get_settings
from app.core.observability import (
    generation_cancellations,
    lifecycle_events,
    publish_lifecycle_event,
    request_id_context,
)
from app.repositories import persistence
from app.schemas.models import AutomationRunReport, AutomationRunRequest
from app.services.automation_jobs import BusyError

router = APIRouter()


_automation_run_lock = asyncio.Lock()


Config = Annotated[Settings, Depends(get_settings)]


def _owner(http: Request, settings: Settings) -> str:
    username = session_username(http.cookies.get(SESSION_COOKIE, ""), settings)
    return f"user:{username}" if username else "service"


@router.post(
    "/api/automation/run",
    response_model=AutomationRunReport,
    responses={202: {"description": "Queued. Poll the job URL in Location."}},
)
async def submit_run(
    request: AutomationRunRequest,
    http: Request,
    response: Response,
    settings: Config,
    background: bool = False,
) -> AutomationRunReport | JSONResponse:
    jobs = persistence.provider.jobs(settings)
    owner = _owner(http, settings)
    try:
        identifier = await asyncio.to_thread(jobs.submit, owner, request.timeout_seconds)
    except BusyError as exc:
        raise HTTPException(409, "A repository BDD run is already in progress") from exc
    response.headers["Location"] = f"/api/automation/runs/{identifier}"
    if background:
        return JSONResponse(
            {"id": identifier, "status": "queued"},
            status_code=202,
            headers={"Location": response.headers["Location"]},
        )
    try:
        async with asyncio.timeout(settings.automation_timeout_seconds + 75):
            while True:
                job = await asyncio.to_thread(jobs.lookup, identifier, owner)
                if job is None:
                    raise HTTPException(404, "Run unavailable")
                if job["status"] not in {"queued", "running", "stopping"}:
                    result = job["result"] or {}
                    if "project" in result:
                        return AutomationRunReport.model_validate(result)
                    if job["status"] == "cancelled":
                        raise HTTPException(499, "BDD execution cancelled.")
                    raise HTTPException(422, result.get("error", "BDD worker unavailable"))
                await asyncio.sleep(0.5)
    except TimeoutError as exc:
        raise HTTPException(504, "Run limit exceeded. Check automation history.") from exc


async def _job(http: Request, settings: Settings, identifier: str, cancel: bool) -> dict[str, Any]:
    owner = (
        None if principal_role(http, settings) in {"admin", "test_lead"} else _owner(http, settings)
    )
    job = await asyncio.to_thread(
        persistence.provider.jobs(settings).lookup, identifier, owner, cancel=cancel
    )
    if not job:
        raise HTTPException(404, "Run unavailable")
    return job


@router.get("/api/automation/runs/{identifier}")
async def run_status(identifier: str, http: Request, settings: Config) -> dict[str, Any]:
    return await _job(http, settings, identifier, False)


@router.post("/api/automation/runs/{identifier}/cancel")
async def stop_run(identifier: str, http: Request, settings: Config) -> dict[str, Any]:
    job = await _job(http, settings, identifier, True)
    return {"cancelled": job["status"] in {"stopping", "cancelled"}, "status": job["status"]}


async def run_automation(
    request: AutomationRunRequest,
    settings: Settings,
    *,
    job_id: str | None = None,
) -> AutomationRunReport:
    return await run_configured_bdd(request, settings, job_id=job_id)


async def run_configured_bdd(
    request: AutomationRunRequest,
    settings: Settings,
    scope: str = "repository-checks",
    *,
    job_id: str | None = None,
) -> AutomationRunReport:
    if _automation_run_lock.locked():
        message = (
            "A repository BDD run is already in progress"
            if scope == "repository-checks"
            else "A BDD run is already in progress"
        )
        raise HTTPException(409, message)
    async with _automation_run_lock:
        try:
            with persistence.provider.jobs(settings).lock("project"):
                return await _run_automation(request, settings, scope, job_id=job_id)
        except Timeout as exc:
            raise HTTPException(409, "Automation project is in use") from exc


async def _run_automation(
    request: AutomationRunRequest,
    settings: Settings,
    scope: str = "repository-checks",
    *,
    job_id: str | None = None,
) -> AutomationRunReport:
    """Run only the repository-approved C# BDD automation project."""
    dashboard = persistence.provider.dashboard(settings.organizational_memory_path)
    run_id = dashboard.start(scope.replace("-", "_"), job_id=job_id)
    request_id = request_id_context.get()
    lifecycle_events.start(request_id)
    generation_cancellations.register(request_id, "repository_bdd_execution")
    final_status = "error"
    final_details: dict[str, object] = {"results_available": False}
    final_summary = "Automation execution ended unexpectedly; inspect server logs."
    try:
        report = await AutomationExecutionAgent(settings).run(request)
        execution_scope = "production-smoke" if settings.is_production else scope
        report = report.model_copy(update={"execution_scope": execution_scope})
        final_status = report.status
        final_details = report.model_dump()
        final_summary = (
            f"Automation run {report.status}: {report.passed} passed, "
            f"{report.failed} failed, {report.skipped} skipped."
        )
        return report
    except AutomationExecutionError as error:
        final_details = {
            "error": str(error),
            "output": error.output,
            "results_available": False,
        }
        final_summary = str(error)
        raise HTTPException(status_code=422, detail=str(error)) from error
    except asyncio.CancelledError as error:
        final_status = "cancelled"
        final_details = {
            "error": "BDD execution cancelled by the user.",
            "results_available": False,
        }
        final_summary = "BDD execution cancelled; runner processes stopped."
        raise HTTPException(499, "BDD execution cancelled.") from error
    finally:
        # Persist only after the terminal event exists, so history and live activity agree.
        publish_lifecycle_event(
            "Automation Execution Agent", "run_csharp_bdd_suite", final_status, final_summary
        )
        dashboard.finish(run_id, final_status, final_details)
        generation_cancellations.unregister(request_id)
        lifecycle_events.complete(request_id)
