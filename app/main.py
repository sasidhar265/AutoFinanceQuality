import asyncio
import io
import logging
import os
import sqlite3
import tempfile
import zipfile
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import TypedDict

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.agents import TestStorageAgent
from app.agents.automation_execution_agent import AutomationExecutionAgent
from app.agents.business_analyst import BusinessAnalystAgent
from app.agents.context_converter_agent import ContextConversionError, ContextConverterAgent
from app.agents.lifecycle_agents import (
    BugReporterAgent,
    BusinessRulesAgent,
    ExecutionAgent,
    KnowledgeAgent,
    MetricsAgent,
    TestDataAgent,
)
from app.agents.multilanguage_agent import MultiLanguageAgent
from app.agents.output_agent import OutputAgent
from app.agents.prompt_orchestrator import PromptOrchestrator, PromptResult
from app.agents.reqnroll_step_definition_agent import (
    ReqnRollStepDefinitionAgent,
    StepDefinitionArtifact,
    StepDefinitionRequest,
)
from app.agents.reqnroll_validation import implementation_findings
from app.agents.requirements_validation import RequirementsBlocked, RequirementsValidationAgent
from app.agents.runner import CopilotGenerationError
from app.agents.test_case_generator_agent import (
    AutomationTestCaseGeneratorAgent,
    ManualTestCaseGeneratorAgent,
    ManualTestingSpecialistAgent,
    ReqForgeTransformerAgent,
    TestCaseGeneratorAgent,
)
from app.agents.test_case_validator import TestCaseValidatorAgent, ValidationReport
from app.agents.workflow_agent import SCENARIO_AGENT, STORY_AGENT
from app.api.automation_routes import router as automation_router
from app.api.dependencies import (
    get_multi_agent_pipeline,
    get_reqnroll_step_definition_agent,
    get_test_generation_service,
)
from app.api.finance_routes import router as finance_router
from app.api.role_access import enforce_role_access, principal_role
from app.api.stlc_routes import router as stlc_router
from app.api.user_routes import router as user_router
from app.api.workflow_routes import router as workflow_router
from app.api.workspace_routes import router as workspace_router
from app.core.auth import (
    GUEST_COOKIE,
    SESSION_COOKIE,
    guest_session_expiry,
    issue_browser_session,
    issue_guest_session,
    valid_guest_session,
    valid_session,
)
from app.core.config import Settings, get_settings
from app.core.monitoring import METRICS_PATH, MonitorHTTP, RuntimeMetrics, worker_available
from app.core.observability import (
    OrganizationHttpMiddleware,
    configure_logging,
    generation_cancellations,
    lifecycle_events,
    publish_lifecycle_event,
    request_id_context,
    ui_log_handler,
)
from app.core.tls import configure_default_ca_bundle
from app.integrations.jira import JiraClient
from app.orchestration.agent_runtime import AgentEvent
from app.orchestration.generator import FallbackGenerator, copilot_error_message
from app.orchestration.pipeline import MultiAgentTestPipeline, TestGenerationService
from app.repositories import persistence
from app.repositories.protected_memory import MemoryProtectionError
from app.repositories.users import authenticate
from app.schemas.models import (
    AcceptanceReceipt,
    AcceptSuiteRequest,
    BusinessRule,
    BusinessRuleDocumentResult,
    DefectDraft,
    DocumentSource,
    ExecutionRequest,
    ExecutionSummary,
    ExpandRequest,
    ExportFormat,
    GenerateRequest,
    GenerationTarget,
    JiraGenerateRequest,
    JiraPublishRequest,
    JiraPublishResult,
    JiraRequirement,
    LlmModel,
    ManualTestingType,
    MetricsReport,
    ReviewFeedbackRequest,
    SuiteRequest,
    TestFormat,
    TestSuite,
)
from app.services.accepted_outputs import AcceptanceError
from app.services.appearance import router as appearance_router
from app.services.dashboard import suite_details
from app.services.document_ingestion import (
    DocumentIngestionError,
    DocumentIngestionService,
    InputAgent,
)
from app.services.domain_profiles import router as domain_profiles_router
from app.services.exporter import suite_to_csv
from app.services.knowledge_agents import KnowledgeAgentError
from app.services.knowledge_agents import router as knowledge_agents_router
from app.services.memory_lifecycle import memory_lifespan
from app.services.model_access import (
    available_model_options,
    failure_reason,
    inspect_model_access,
)
from app.services.stlc import LifecycleError
from app.services.website_framework import (
    WebsiteFrameworkResult,
    build_website_framework,
    framework_target,
)
from app.services.website_inspection import WebsiteInspectionError
from automation.generators.automation_layout import validate_layout
from automation.generators.script_packs import router as script_pack_router

configure_default_ca_bundle()
settings_at_startup = get_settings()
configure_logging(
    settings_at_startup.log_level,
    settings_at_startup.json_logs,
    settings=settings_at_startup,
)

app = FastAPI(
    lifespan=memory_lifespan,
    title="AutoFinanceQuality API",
    version="0.1.0",
    description="Governed multi-agent conversion of product requirements into validated tests.",
    docs_url=None,
    redoc_url=None if settings_at_startup.is_production else "/redoc",
    openapi_url="/openapi.json",
)
app.add_middleware(
    OrganizationHttpMiddleware,
    settings=settings_at_startup,
)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=settings_at_startup.allowed_host_list,
)
runtime_metrics = RuntimeMetrics()
app.add_middleware(MonitorHTTP, metrics=runtime_metrics)


# Keep process probes independent of workspace role and domain lookups. HTTP middleware
# still validates the host and requires the dedicated bearer for the metrics route.
@app.get(METRICS_PATH, include_in_schema=False)
def operations_metrics() -> Response:
    return Response(
        runtime_metrics.scrape(settings_at_startup),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@app.get("/api/live")
async def liveness() -> dict[str, bool]:
    """Report process liveness without touching providers or persistent storage."""
    return {"ok": True}


def readiness_settings() -> Settings:
    try:
        return get_settings()
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(
            503, detail={"ready": False, "checks": {"agent_profile": False}}
        ) from error


@app.get("/api/ready")
def readiness(settings: Settings = Depends(readiness_settings)) -> dict[str, object]:
    """Verify local dependencies needed to accept work; no premium AI request is consumed."""
    checks: dict[str, bool] = {
        "configuration": True,
        "agent_profile": True,
        "memory": True,
    }
    profile = (
        settings.copilot_working_directory / ".github" / "agent-profiles" / settings.agent_profile
    )

    checks["agent_profile"] = (
        profile.is_dir()
        or persistence.provider.profiles(settings).custom(settings.agent_profile) is not None
    )
    checks["worker"] = worker_available(settings)
    try:
        for folder in {
            settings.organizational_memory_path.parent,
            settings.user_database_path.parent,
        }:
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=folder) as probe:
                probe.write(b"ok")
                probe.flush()
        checks["storage"] = True
    except OSError:
        checks["storage"] = False
    if settings.organizational_memory_enabled:
        memory_parent = settings.organizational_memory_path.parent
        try:
            memory_parent.mkdir(parents=True, exist_ok=True)
            checks["memory"] = os.access(memory_parent, os.W_OK)
            if checks["memory"]:
                persistence.provider.memory(settings).count()
        except (OSError, sqlite3.Error, MemoryProtectionError):
            checks["memory"] = False
    ready = all(checks.values())
    if not ready:
        raise HTTPException(status_code=503, detail={"ready": False, "checks": checks})
    return {"ready": True, "checks": checks, "upstream_copilot_checked": False}


# Apply role checks to every workspace router and endpoint registered below.
app.router.dependencies.append(Depends(enforce_role_access))
app.include_router(domain_profiles_router)
app.include_router(knowledge_agents_router)
app.include_router(appearance_router)
app.include_router(user_router)
app.include_router(workspace_router)
app.include_router(stlc_router)
app.include_router(workflow_router)
app.include_router(automation_router)
app.include_router(script_pack_router)
app.include_router(finance_router)


@app.exception_handler(LifecycleError)
async def lifecycle_error(request: Request, error: LifecycleError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(error)})


app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
INDEX = Path(__file__).parent / "static" / "index.html"
DOCUMENTATION = Path(__file__).parent / "static" / "documentation.html"
LOGS = Path(__file__).parent / "static" / "logs.html"
KNOWLEDGE = Path(__file__).parent / "static" / "knowledge.html"
LOGIN = Path(__file__).parent / "static" / "login.html"
logger = logging.getLogger(__name__)
HTML_HEADERS = {"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"}


class FinanceContextArgs(TypedDict, total=False):
    finance_product_id: str | None
    finance_journey_ids: list[str] | None
    finance_calculation: dict[str, object] | None


def parse_business_rule_lines(value: str) -> list[BusinessRule]:
    """Parse editable rule overlays while preserving explicit BR identifiers."""
    rules: list[BusinessRule] = []
    seen: set[str] = set()
    for index, raw_line in enumerate(value.splitlines(), 1):
        line = raw_line.strip()
        if not line:
            continue
        candidate_id, separator, candidate_description = line.partition(":")
        if separator and candidate_id.strip().upper().startswith("BR-"):
            rule_id = candidate_id.strip().upper()
            description = candidate_description.strip()
        else:
            rule_id = f"BR-{index:03d}"
            description = line
        if rule_id in seen:
            raise DocumentIngestionError(f"Business rule {rule_id} is duplicated.")
        try:
            rule = BusinessRule(id=rule_id, description=description)
        except ValueError as error:
            raise DocumentIngestionError(
                f"Business rule line {index} must use BR-ID: description."
            ) from error
        rules.append(rule)
        seen.add(rule_id)
    if len(rules) > 100:
        raise DocumentIngestionError("A maximum of 100 business rules can be supplied.")
    return rules


def business_rules_from_document_text(value: str) -> list[BusinessRule]:
    """Convert extracted document rows into a complete replacement rule overlay."""
    candidates: list[str] = []
    for raw_line in value.splitlines():
        line = raw_line.strip().lstrip("•-*–— ").strip()
        if not line or line.casefold().startswith("sheet:"):
            continue
        candidates.append(line)
    if not candidates:
        raise DocumentIngestionError("The uploaded document contains no readable business rules.")
    normalized: list[str] = []
    for index, line in enumerate(candidates, 1):
        candidate_id, separator, description = line.partition(":")
        if separator and candidate_id.strip().upper().startswith("BR-"):
            normalized.append(f"{candidate_id.strip().upper()}: {description.strip()}")
        else:
            normalized.append(f"BR-UPLOAD-{index:03d}: {line}")
    return parse_business_rule_lines("\n".join(normalized))


def log_operation_failure(operation: str, status_code: int, error: Exception) -> None:
    """Record actionable failure context and a payload-free traceback for diagnostics."""
    logger.error(
        "operation_failed operation=%s status=%s error_type=%s",
        operation,
        status_code,
        type(error).__name__,
        exc_info=(type(error), error, error.__traceback__),
    )


def complete_lifecycle_action(agent: str, action: str, summary: str) -> None:
    publish_lifecycle_event(agent, action, "success", summary)
    lifecycle_events.complete(request_id_context.get())


class DocumentGenerationResult(DocumentSource):
    source_request: GenerateRequest | None = None
    suite: TestSuite
    validation: ValidationReport
    trace: list[AgentEvent] = Field(default_factory=list)


class AgentRunResult(BaseModel):
    source_request: GenerateRequest | None = None
    suite: TestSuite
    validation: ValidationReport
    trace: list[AgentEvent]


class JiraGenerationResult(AgentRunResult):
    requirement: JiraRequirement


class ContextConversionRequest(BaseModel):
    suite: TestSuite
    validation: ValidationReport


class MetricsRequest(SuiteRequest):
    execution: ExecutionSummary | None = None
    defects: list[DefectDraft] = Field(default_factory=list)


class CompanyDocument(BaseModel):
    id: str
    title: str
    content: str


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=500)


COMPANY_DOCUMENTS = {
    "prerequisites": (
        "Company project prerequisites",
        Path(__file__).parent / "documentation" / "company-project-prerequisites.md",
    ),
    "requirements": (
        "Company solution requirements",
        Path(__file__).parent / "documentation" / "company-solution-requirements.md",
    ),
    "checklist": (
        "Company implementation checklist",
        Path(__file__).parent / "documentation" / "company-implementation-checklist.md",
    ),
}


@app.get("/login", include_in_schema=False)
async def login_page(request: Request) -> Response:
    if settings_at_startup.direct_workspace_access or valid_session(
        request.cookies.get(SESSION_COOKIE, ""), settings_at_startup
    ):
        return RedirectResponse("/", status_code=303)
    if settings_at_startup.temporary_guest_access_active:
        html = LOGIN.read_text().replace('id="guest-entry" hidden', 'id="guest-entry"')
        deadline = settings_at_startup.temporary_guest_access_until
        assert deadline is not None
        if deadline.time() == time.min:
            last_day = deadline.date() - timedelta(days=1)
            expiry = f"Guest access is open through {last_day.day} {last_day:%B %Y}."
        else:
            expiry = f"Guest access ends on {deadline.day} {deadline:%B %Y at %H:%M %z}."
        html = html.replace(
            "Guest access is available for a limited time.",
            expiry,
        )
        return Response(html, media_type="text/html", headers=HTML_HEADERS)
    return FileResponse(LOGIN, headers=HTML_HEADERS)


@app.post("/guest", include_in_schema=False)
async def continue_as_guest() -> Response:
    if not settings_at_startup.temporary_guest_access_active:
        raise HTTPException(403, "Guest access has ended. Please sign in.")
    deadline = settings_at_startup.temporary_guest_access_until
    assert deadline is not None
    guest_session = issue_guest_session(settings_at_startup)
    guest_expires = guest_session_expiry(guest_session, settings_at_startup)
    assert guest_expires is not None
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        GUEST_COOKIE,
        guest_session,
        expires=datetime.fromtimestamp(guest_expires, UTC),
        max_age=guest_expires - int(datetime.now(UTC).timestamp()),
        httponly=True,
        secure=settings_at_startup.is_production,
        samesite="strict",
        path="/",
    )
    response.delete_cookie(SESSION_COOKIE, path="/", samesite="strict")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/auth/login", include_in_schema=False)
def login(credentials: LoginRequest) -> Response:
    if not settings_at_startup.browser_login_enabled:
        raise HTTPException(status_code=503, detail="Browser login is not configured")
    user = authenticate(settings_at_startup, credentials.username, credentials.password)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid username or password")
    response = Response(content='{"authenticated":true}', media_type="application/json")
    response.delete_cookie(GUEST_COOKIE, path="/", samesite="strict")
    response.set_cookie(
        SESSION_COOKIE,
        issue_browser_session(user["username"], settings_at_startup),
        max_age=settings_at_startup.session_ttl_seconds,
        httponly=True,
        secure=settings_at_startup.is_production,
        samesite="strict",
        path="/",
    )
    return response


def clear_auth_cookies(response: Response) -> Response:
    for cookie in (SESSION_COOKIE, GUEST_COOKIE):
        response.delete_cookie(
            cookie,
            path="/",
            secure=settings_at_startup.is_production,
            httponly=True,
            samesite="strict",
        )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/auth/logout", include_in_schema=False)
async def logout() -> Response:
    return clear_auth_cookies(
        Response(content='{"authenticated":false}', media_type="application/json")
    )


@app.post("/logout", include_in_schema=False)
async def browser_logout() -> Response:
    return clear_auth_cookies(RedirectResponse("/login", status_code=303))


@app.get("/project-dashboard", include_in_schema=False)
@app.get("/progress", include_in_schema=False)
@app.get("/quality-lifecycle", include_in_schema=False)
@app.get("/products", include_in_schema=False)
@app.get("/auto-finance-guide", include_in_schema=False)
@app.get("/usage", include_in_schema=False)
@app.get("/", include_in_schema=False)
async def index(request: Request) -> Response:
    if request.url.path == "/" and request.query_params.get("view") == "ba-agent":
        return RedirectResponse("/?view=brd-validation", status_code=303)
    if not valid_session(
        request.cookies.get(SESSION_COOKIE, ""), settings_at_startup
    ) and valid_guest_session(request.cookies.get(GUEST_COOKIE, ""), settings_at_startup):
        html = INDEX.read_text().replace(
            '<body data-access-pending="true">',
            '<body data-access-pending="true" data-guest="true">',
            1,
        )
        return Response(html, media_type="text/html", headers=HTML_HEADERS)
    return FileResponse(INDEX, headers=HTML_HEADERS)


@app.get("/docs", include_in_schema=False)
async def api_documentation() -> FileResponse:
    return FileResponse(
        DOCUMENTATION.with_name("api-docs.html"),
        headers={"Cache-Control": "no-store"},
    )


@app.exception_handler(KnowledgeAgentError)
async def knowledge_agent_error(request: Request, error: KnowledgeAgentError) -> JSONResponse:
    return JSONResponse(status_code=error.status, content={"detail": str(error)})


@app.get("/knowledge-agents", include_in_schema=False)
async def knowledge_agents_page() -> FileResponse:
    return FileResponse(DOCUMENTATION.with_name("knowledge-agents.html"), headers=HTML_HEADERS)


@app.get("/settings", include_in_schema=False)
async def appearance_settings() -> FileResponse:
    return FileResponse(DOCUMENTATION.with_name("settings.html"), headers=HTML_HEADERS)


@app.get("/agent-information", include_in_schema=False)
async def agent_information() -> FileResponse:
    return FileResponse(DOCUMENTATION.with_name("agent-information.html"), headers=HTML_HEADERS)


@app.get("/documentation", include_in_schema=False)
async def documentation() -> FileResponse:
    return FileResponse(DOCUMENTATION, headers=HTML_HEADERS)


@app.get("/user-guide", include_in_schema=False)
async def user_guide() -> FileResponse:
    return FileResponse(DOCUMENTATION.with_name("user-guide.html"), headers=HTML_HEADERS)


@app.get("/logs", include_in_schema=False)
async def logs() -> FileResponse:
    return FileResponse(LOGS, headers=HTML_HEADERS)


@app.get("/knowledge", include_in_schema=False)
async def knowledge() -> FileResponse:
    return FileResponse(KNOWLEDGE, headers=HTML_HEADERS)


@app.get("/api/documentation/company/{document_id}", response_model=CompanyDocument)
async def company_document(document_id: str) -> CompanyDocument:
    document = COMPANY_DOCUMENTS.get(document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Unknown company document")
    title, path = document
    try:
        content = path.read_text(encoding="utf-8")
    except OSError as error:
        logger.error("company_document_unavailable document_id=%s", document_id)
        raise HTTPException(
            status_code=503,
            detail="This planning document is unavailable in this deployment. "
            "Contact the administrator to restore the documentation files.",
        ) from error
    return CompanyDocument(id=document_id, title=title, content=content)


@app.get("/api/health")
async def health(
    request: Request, settings: Settings = Depends(get_settings)
) -> dict[str, bool | str | int]:
    if not settings.direct_workspace_access and principal_role(request, settings) is None:
        return {"ok": True, "execution_host": "local-fastapi-uvicorn"}
    memory = persistence.provider.memory(settings)
    output_agent = persistence.provider.outputs(memory)
    return {
        "ok": True,
        "execution_host": "local-fastapi-uvicorn",
        "ai_provider": "automatic-fallback",
        "active_agent": FallbackGenerator.descriptor.display_name,
        "agent_runtime_id": FallbackGenerator.descriptor.runtime_id,
        "copilot_model": settings.copilot_model or "organization-default",
        "gemini_model": settings.gemini_model,
        "gemini_configured": bool(settings.gemini_api_key_value),
        "openai_model": settings.openai_model,
        "openai_configured": bool(settings.openai_api_key_value),
        "codex_model": settings.codex_model or "account-default",
        "agent_profile": settings.agent_profile,
        "copilot_auth": "token" if settings.copilot_github_token else "signed-in-user",
        "organizational_memory": "enabled"
        if settings.organizational_memory_enabled
        else "disabled",
        "organizational_memory_entries": memory.count(),
        "approved_output_entries": output_agent.count(),
        "approved_scenario_entries": output_agent.scenario_count(),
        "jira_configured": all(
            [settings.jira_base_url, settings.jira_email, settings.jira_api_token]
        ),
    }


@app.get("/api/llm/models")
async def llm_models(settings: Settings = Depends(get_settings)) -> dict[str, object]:
    """List only configured, permitted model routes with available reported quota."""
    return {"models": await available_model_options(settings)}


@app.get("/api/llm/models/{model_id}/access")
async def llm_model_access(
    model_id: LlmModel,
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Inspect model policy and quota without consuming a generation request."""
    try:
        return await inspect_model_access(settings, model_id.value)
    except RequirementsBlocked:
        raise
    except Exception as error:
        log_operation_failure("llm_model_access", 503, error)
        raise HTTPException(
            status_code=503,
            detail=f"Unable to verify AI provider access: {failure_reason(settings, error)}",
        ) from error


@app.get("/api/agents")
async def list_agents() -> list[dict[str, object]]:
    """List the functional agents in execution order."""
    registered = [
        agent.model_dump(mode="json")
        for agent in (
            InputAgent.descriptor,
            BusinessRulesAgent.descriptor,
            RequirementsValidationAgent.descriptor,
            BusinessAnalystAgent.descriptor,
            STORY_AGENT,
            SCENARIO_AGENT,
            KnowledgeAgent.descriptor,
            TestCaseGeneratorAgent.descriptor,
            ReqForgeTransformerAgent.descriptor,
            ManualTestCaseGeneratorAgent.descriptor,
            ManualTestingSpecialistAgent.descriptor,
            AutomationTestCaseGeneratorAgent.descriptor,
            TestCaseValidatorAgent.descriptor,
            ContextConverterAgent.descriptor,
            OutputAgent.descriptor,
            TestStorageAgent.descriptor,
            TestDataAgent.descriptor,
            ExecutionAgent.descriptor,
            AutomationExecutionAgent.descriptor,
            MultiLanguageAgent.descriptor,
            BugReporterAgent.descriptor,
            MetricsAgent.descriptor,
        )
    ]

    settings = get_settings()
    for item in persistence.provider.knowledge(settings).inventory():
        published = item["published"]
        if published and published["definition"]["profile"] == settings.agent_profile:
            definition = published["definition"]
            registered.append(
                {
                    "id": item["id"],
                    "name": definition["name"],
                    "kind": "knowledge",
                    "purpose": definition["purpose"],
                    "runtime": "published-knowledge-context",
                    "capabilities": definition["stages"],
                    "instruction_file": (
                        f"/knowledge-agents#{item['id']} · revision {published['revision']}"
                    ),
                }
            )
    return registered


@app.get("/api/logs")
async def application_logs(request_id: str = "", limit: int = 100) -> dict[str, object]:
    """Return bounded operational logs, optionally filtered by an exact correlation ID."""
    if request_id and not request_id.isascii():
        raise HTTPException(status_code=422, detail="Reference ID must contain ASCII characters")
    safe_limit = max(1, min(limit, 200))
    entries = ui_log_handler.search(request_id=request_id.strip(), limit=safe_limit)
    return {"entries": entries, "count": len(entries)}


@app.get("/api/generation/{request_id}/events")
async def generation_events(request_id: str, after: int = 0) -> dict[str, object]:
    """Return incremental, payload-free lifecycle activity for one correlated generation."""
    if not request_id.isascii() or len(request_id) > 128 or after < 0:
        raise HTTPException(status_code=422, detail="Invalid lifecycle event query")
    return lifecycle_events.read(request_id, after)


@app.post("/api/generate", response_model=TestSuite)
async def generate(
    request: GenerateRequest,
    service: TestGenerationService = Depends(get_test_generation_service),
) -> TestSuite:
    try:
        return await service.generate(request)
    except CopilotGenerationError as error:
        log_operation_failure("generate", 503, error)
        raise HTTPException(status_code=503, detail=str(error)) from error
    except RequirementsBlocked:
        raise
    except Exception as error:
        log_operation_failure("generate", 502, error)
        raise HTTPException(status_code=502, detail=copilot_error_message(error)) from error


@app.post("/api/test-data", response_model=TestSuite)
async def generate_test_data(request: SuiteRequest) -> TestSuite:
    """Fill missing case-aligned values with safe synthetic test data."""
    suite = TestDataAgent().generate(request.suite)
    complete_lifecycle_action(
        "Test Data Agent",
        "generate_synthetic_data",
        f"Prepared case-aligned synthetic data for {len(suite.test_cases)} cases.",
    )
    return suite


@app.post("/api/execution", response_model=ExecutionSummary)
async def summarize_execution(
    request: ExecutionRequest, settings: Settings = Depends(get_settings)
) -> ExecutionSummary:
    """Validate and summarize results supplied by an approved execution source."""
    try:
        summary = ExecutionAgent().summarize(request)
        dashboard = persistence.provider.dashboard(settings.organizational_memory_path)
        details = suite_details(request.suite, False)
        statuses = {item.case_id: item.status.value for item in summary.results}
        recorded_results = {item.case_id: item for item in summary.results}
        for case in details["cases"]:
            case["execution"] = statuses.get(case["id"], "not_run")
            result = recorded_results.get(case["id"])
            if result is not None:
                case["actual_result"] = result.actual_result
                case["duration_ms"] = result.duration_ms
        details.update(summary.model_dump(mode="json", exclude={"results"}))
        dashboard.finish(dashboard.start("case_execution"), "completed", details)
        complete_lifecycle_action(
            "Execution Agent",
            "summarize_execution",
            f"Summarized {summary.total} reviewed results with a {summary.pass_rate}% pass rate.",
        )
        return summary
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/api/defects", response_model=list[DefectDraft])
async def draft_defects(request: ExecutionRequest) -> list[DefectDraft]:
    """Create human-review-required defect drafts from failed test results."""
    try:
        ExecutionAgent().summarize(request)
        defects = BugReporterAgent().draft(request.suite, request.results)
        complete_lifecycle_action(
            "Bug Reporter Agent",
            "draft_defects",
            f"Created {len(defects)} review-required defect drafts from failed evidence.",
        )
        return defects
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/api/metrics", response_model=MetricsReport)
async def generate_metrics(request: MetricsRequest) -> MetricsReport:
    """Calculate transparent coverage, execution, and defect metrics."""
    report = MetricsAgent().calculate(request.suite, request.execution, request.defects)
    complete_lifecycle_action(
        "Metrics Agent",
        "calculate_metrics",
        f"Calculated metrics for {report.total_tests} tests and {report.total_defects} defects.",
    )
    return report


@app.post("/api/reviews")
async def save_review_feedback(
    review: ReviewFeedbackRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    """Save requirement-scoped corrections before requesting a new generation."""
    memory = persistence.provider.memory(settings)
    try:
        request = BusinessRulesAgent().enrich(review.request, settings)
        review_id = memory.save_review(request, review.suite, review.comments, review.test_case_id)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    publish_lifecycle_event(
        "Knowledge Agent",
        "save_review",
        "success",
        "Saved user review comments for future generation of these requirements.",
    )
    return {"review_id": review_id, "status": "saved"}


@app.post("/api/agent/run", response_model=AgentRunResult | WebsiteFrameworkResult | PromptResult)
async def run_agent(
    request: GenerateRequest,
    pipeline: MultiAgentTestPipeline = Depends(get_multi_agent_pipeline),
) -> AgentRunResult | WebsiteFrameworkResult | PromptResult:
    """Run the deterministic DecisionAgent routing flow and its governed specialists."""
    request_id = request_id_context.get()
    lifecycle_events.start(request_id)
    publish_lifecycle_event(
        "Input Agent",
        "normalize_text",
        "success",
        "Validated and normalized the UI requirement into the typed request envelope.",
    )
    generation_cancellations.register(request_id, "agent_test_case_generation")
    try:
        if request.interpret_prompt:
            return await PromptOrchestrator(get_settings()).run(request, pipeline)
        target = framework_target(request)
        if target:
            return await build_website_framework(request, target, get_settings())
        result = await pipeline.run(request)
        return AgentRunResult(
            source_request=request,
            suite=result.suite,
            validation=result.validation,
            trace=list(getattr(result, "trace", ())),
        )
    except WebsiteInspectionError as error:
        publish_lifecycle_event("Website Framework Agent", "discovery", "failed", str(error))
        raise HTTPException(422, str(error)) from error
    except CopilotGenerationError as error:
        publish_lifecycle_event(
            "OrchestratorAgent",
            "coordinate",
            "failed",
            "Coordinator stopped safely before completing the governed lifecycle.",
        )
        log_operation_failure("agent_run", 503, error)
        raise HTTPException(status_code=503, detail=str(error)) from error
    except RequirementsBlocked:
        raise
    except Exception as error:
        log_operation_failure("agent_run", 502, error)
        raise HTTPException(status_code=502, detail=copilot_error_message(error)) from error
    finally:
        generation_cancellations.unregister(request_id)
        lifecycle_events.complete(request_id)


@app.post("/api/generate/document", response_model=DocumentGenerationResult)
async def generate_from_document(
    file: UploadFile = File(...),
    output_format: TestFormat = Form(TestFormat.NORMAL),
    generation_target: GenerationTarget = Form(GenerationTarget.AUTO),
    manual_testing_type: ManualTestingType = Form(ManualTestingType.API),
    llm_model: LlmModel = Form(LlmModel.AUTO_FALLBACK),
    additional_context: str = Form(""),
    business_rules: str = Form(""),
    finance_product_id: str = Form(""),
    finance_journey_ids: str = Form(""),
    finance_calculation: str = Form(""),
    pipeline: MultiAgentTestPipeline = Depends(get_multi_agent_pipeline),
) -> DocumentGenerationResult:
    """Extract requirements, generate test cases, then independently validate them."""
    filename = file.filename or "uploaded-document"
    request_id = request_id_context.get()
    lifecycle_events.start(request_id)
    publish_lifecycle_event(
        "Input Agent",
        "ingest_document",
        "running",
        "Reading the supported document within configured safety limits.",
    )
    generation_cancellations.register(request_id, "document_test_case_generation")
    try:
        if file.size is not None and file.size > settings_at_startup.max_upload_bytes:
            raise DocumentIngestionError(
                "The uploaded document exceeds the "
                f"{settings_at_startup.max_upload_bytes}-byte limit."
            )
        rules = parse_business_rule_lines(business_rules)
        calculation_context: dict[str, object] | None = None
        if finance_calculation:
            from app.services.finance_calculations import calculation_adapter

            try:
                calculation_context = calculation_adapter.validate_json(
                    finance_calculation
                ).model_dump(mode="json")
            except ValueError:
                raise DocumentIngestionError(
                    "Invalid finance reference calculation context"
                ) from None
        finance_context: FinanceContextArgs = {}
        if finance_product_id or finance_journey_ids or finance_calculation:
            finance_context = {
                "finance_product_id": finance_product_id or None,
                "finance_journey_ids": [
                    item.strip() for item in finance_journey_ids.split(",") if item.strip()
                ],
                "finance_calculation": calculation_context,
            }
        result = await pipeline.run_document(
            filename,
            await file.read(),
            additional_context,
            output_format,
            rules,
            manual_testing_type,
            generation_target,
            llm_model,
            **finance_context,
        )
        document = result.document
        assert document is not None
        publish_lifecycle_event(
            "Input Agent",
            "ingest_document",
            "success",
            f"Extracted {len(document.text)} normalized characters for the request envelope.",
        )
        return DocumentGenerationResult(
            source_request=result.source_request,
            filename=document.filename,
            media_type=document.media_type,
            extracted_characters=len(document.text),
            suite=result.suite,
            validation=result.validation,
            trace=list(getattr(result, "trace", ())),
        )
    except DocumentIngestionError as error:
        log_operation_failure("document_generation", 422, error)
        raise HTTPException(status_code=422, detail=str(error)) from error
    except CopilotGenerationError as error:
        log_operation_failure("document_generation", 503, error)
        raise HTTPException(status_code=503, detail=str(error)) from error
    except RequirementsBlocked:
        raise
    except Exception as error:
        log_operation_failure("document_generation", 502, error)
        raise HTTPException(status_code=502, detail=copilot_error_message(error)) from error
    finally:
        generation_cancellations.unregister(request_id)
        lifecycle_events.complete(request_id)


@app.post("/api/business-rules/document", response_model=BusinessRuleDocumentResult)
async def import_business_rule_document(
    file: UploadFile = File(...), settings: Settings = Depends(get_settings)
) -> BusinessRuleDocumentResult:
    """Extract a document into a replacement business-rule overlay for user review."""
    filename = file.filename or "business-rules-document"
    try:
        if file.size is not None and file.size > settings.max_upload_bytes:
            raise DocumentIngestionError(
                f"The uploaded document exceeds the {settings.max_upload_bytes}-byte limit."
            )
        document = DocumentIngestionService(max_file_bytes=settings.max_upload_bytes).extract(
            filename, await file.read()
        )
        rules = business_rules_from_document_text(document.text)
        return BusinessRuleDocumentResult(
            filename=document.filename,
            media_type=document.media_type,
            extracted_characters=len(document.text),
            business_rules=rules,
        )
    except DocumentIngestionError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/api/generation/{request_id}/cancel")
async def cancel_generation(request_id: str) -> dict[str, bool | str]:
    cancelled = generation_cancellations.cancel(request_id)
    return {"request_id": request_id, "cancelled": cancelled}


@app.post("/api/generate/expand", response_model=TestSuite)
async def expand_generation(
    expansion: ExpandRequest,
    service: TestGenerationService = Depends(get_test_generation_service),
) -> TestSuite:
    try:
        return await service.expand(expansion)
    except CopilotGenerationError as error:
        log_operation_failure("expand_generation", 503, error)
        raise HTTPException(status_code=503, detail=str(error)) from error
    except RequirementsBlocked:
        raise
    except Exception as error:
        log_operation_failure("expand_generation", 502, error)
        raise HTTPException(status_code=502, detail=copilot_error_message(error)) from error


@app.post("/api/export/csv")
async def export_csv(suite: TestSuite) -> Response:
    from app.agents.context_converter_agent import require_manual_document_export

    try:
        require_manual_document_export(suite)
    except ContextConversionError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return Response(
        suite_to_csv(suite),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="test-cases.csv"'},
    )


@app.post("/api/context-converter/{output_format}")
async def convert_validated_context(
    output_format: ExportFormat,
    request: ContextConversionRequest,
    settings: Settings = Depends(get_settings),
) -> Response:
    """Convert only quality-gate-approved output into Xray/Jira interchange files."""
    try:
        artifact = ContextConverterAgent().convert(request.suite, request.validation, output_format)
        persistence.provider.outputs(persistence.provider.memory(settings)).store(
            request.suite, output_format, artifact
        )
        complete_lifecycle_action(
            "Context Converter → Output Agent",
            "convert_and_store",
            f"Produced and retained the approved {output_format.value} artifact.",
        )
    except ContextConversionError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return Response(
        artifact.content,
        media_type=artifact.media_type,
        headers={"Content-Disposition": f'attachment; filename="{artifact.filename}"'},
    )


@app.post("/api/output/accept", response_model=AcceptanceReceipt)
async def accept_selected_tests(
    request: AcceptSuiteRequest,
    settings: Settings = Depends(get_settings),
) -> AcceptanceReceipt:
    """Persist explicitly selected, quality-gate-approved manual and automation artifacts."""
    try:
        receipt = persistence.provider.accepted(settings).accept(request)
        complete_lifecycle_action(
            "Output Agent",
            "accept_selected_tests",
            (
                f"Accepted {len(receipt.selected_case_ids)} cases into "
                f"{len(receipt.artifacts)} artifacts."
            ),
        )
        return receipt
    except AcceptanceError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/api/step-definitions/bindings", response_model=StepDefinitionArtifact)
async def generate_binding_declarations(
    request: StepDefinitionRequest,
    agent: ReqnRollStepDefinitionAgent = Depends(get_reqnroll_step_definition_agent),
) -> StepDefinitionArtifact:
    """Return binding stubs only; full implementations require the separate pack action."""
    try:
        return agent.generate_bindings(request)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/api/step-definitions/reqnroll", response_model=StepDefinitionArtifact)
async def generate_reqnroll_step_definitions(
    request: StepDefinitionRequest,
    agent: ReqnRollStepDefinitionAgent = Depends(get_reqnroll_step_definition_agent),
) -> StepDefinitionArtifact:
    """Generate reviewable C# bindings from Quality Gate-approved automation scenarios."""
    request_id = request_id_context.get()
    generation_cancellations.register(request_id, "reqnroll_full_pack_generation")
    try:
        artifact = await agent.generate(request)
        complete_lifecycle_action(
            "ReqnRoll Agent",
            "generate_step_definitions",
            (
                f"Generated {len(artifact.files)} C# files with "
                f"{len(artifact.coverage)} step mappings."
            ),
        )
        return artifact
    except asyncio.CancelledError as error:
        raise HTTPException(status_code=499, detail="Full C# pack generation cancelled.") from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except CopilotGenerationError as error:
        log_operation_failure("generate_reqnroll_step_definitions", 503, error)
        raise HTTPException(status_code=503, detail=str(error)) from error
    finally:
        generation_cancellations.unregister(request_id)
        lifecycle_events.complete(request_id)


@app.post("/api/step-definitions/download")
async def download_step_definitions(artifact: StepDefinitionArtifact) -> Response:
    """Keep bindings and their supporting C# files separate in a downloadable archive."""
    try:
        validate_layout(artifact.files)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    findings = implementation_findings(artifact)
    if findings:
        raise HTTPException(
            status_code=422, detail="Regenerate complete C# files. " + " ".join(findings)
        )
    names: set[str] = set()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for file in artifact.files:
            parts = file.path.split("/")
            if any(part in {"", ".", ".."} for part in parts) or file.path in names:
                raise HTTPException(status_code=422, detail="Unsafe or duplicate C# file path.")
            names.add(file.path)
            archive.writestr(file.path, file.content)
    return Response(
        content=output.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="ReqnRollStepDefinitions.zip"'},
    )


@app.post("/api/jira/publish", response_model=JiraPublishResult)
async def publish_to_jira(
    request: JiraPublishRequest, settings: Settings = Depends(get_settings)
) -> JiraPublishResult:
    try:
        selected_ids = set(request.selected_case_ids)
        selected_cases = [case for case in request.suite.test_cases if case.id in selected_ids]
        missing_ids = selected_ids - {case.id for case in selected_cases}
        if missing_ids:
            raise HTTPException(
                status_code=422,
                detail=f"Unknown selected test case IDs: {', '.join(sorted(missing_ids))}",
            )
        selected_suite = request.suite.model_copy(update={"test_cases": selected_cases})
        result = await JiraClient(settings).publish(
            request.issue_key.upper(), selected_suite, request.add_comment
        )
        complete_lifecycle_action(
            "Jira Publishing Agent",
            "publish_selected_cases",
            f"Published {len(selected_cases)} explicitly selected cases to {result.issue_key}.",
        )
        return result
    except HTTPException:
        raise
    except RuntimeError as error:
        log_operation_failure("jira_publish", 503, error)
        raise HTTPException(status_code=503, detail=str(error)) from error
    except RequirementsBlocked:
        raise
    except Exception as error:
        log_operation_failure("jira_publish", 502, error)
        raise HTTPException(status_code=502, detail="Jira publish failed") from error


@app.get("/api/jira/issues/{issue_key}/requirements", response_model=JiraRequirement)
async def read_jira_requirement(
    issue_key: str, settings: Settings = Depends(get_settings)
) -> JiraRequirement:
    """Fetch description and acceptance criteria from a Jira/Xray project issue."""
    import re

    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*-\d+", issue_key):
        raise HTTPException(status_code=422, detail="Invalid Jira issue key")
    try:
        return await JiraClient(settings).read_requirement(issue_key.upper())
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except httpx.HTTPStatusError as error:
        status = 404 if error.response.status_code == 404 else 502
        raise HTTPException(status_code=status, detail="Unable to read the Jira issue") from error


@app.post("/api/jira/generate", response_model=JiraGenerationResult)
async def generate_from_jira(
    request: JiraGenerateRequest,
    settings: Settings = Depends(get_settings),
    pipeline: MultiAgentTestPipeline = Depends(get_multi_agent_pipeline),
) -> JiraGenerationResult:
    """Fetch a Jira/Xray story and run it through the governed test pipeline."""
    try:
        requirement = await JiraClient(settings).read_requirement(request.issue_key.upper())
        generated = await pipeline.run(
            GenerateRequest(
                description=requirement.generation_description,
                additional_context=request.additional_context,
                output_format=request.output_format,
                generation_target=request.generation_target,
                manual_testing_type=request.manual_testing_type,
                llm_model=request.llm_model,
            )
        )
        return JiraGenerationResult(
            requirement=requirement,
            suite=generated.suite,
            validation=generated.validation,
            trace=list(getattr(generated, "trace", ())),
        )
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except httpx.HTTPStatusError as error:
        status = 404 if error.response.status_code == 404 else 502
        raise HTTPException(status_code=status, detail="Unable to read the Jira issue") from error
    except CopilotGenerationError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
