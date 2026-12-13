"""Five-stage requirement workflow; execution stays within the configured project."""

import asyncio
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import ValidationError

from app.agents.business_analyst import BAReport, BusinessAnalystAgent
from app.agents.context_converter_agent import ContextConverterAgent
from app.agents.prompt_orchestrator import PromptIntent, PromptOrchestrator
from app.agents.requirements_validation import RequirementsReport, RequirementsValidationAgent
from app.agents.runner import CopilotGenerationError
from app.agents.test_case_validator import TestCaseValidatorAgent
from app.agents.workflow_agent import (
    WorkflowAgent,
    select_test_scenarios,
    test_case_batches,
    test_case_request,
)
from app.api.automation_routes import run_configured_bdd
from app.api.dependencies import get_multi_agent_pipeline
from app.core.auth import GUEST_COOKIE, guest_session_expiry
from app.core.config import Settings, get_settings
from app.core.observability import (
    generation_cancellations,
    lifecycle_events,
    publish_lifecycle_event,
    request_id_context,
)
from app.integrations.jira import JiraClient
from app.orchestration.pipeline import MultiAgentTestPipeline
from app.schemas.models import AutomationRunRequest, GenerateRequest, SuiteRequest, TestSuite
from app.schemas.workflow_models import (
    JiraStoriesRequest,
    ScenarioHandoff,
    Scenarios,
    Stories,
    StoryHandoff,
    TestPlanRequest,
    TestPlanResult,
)
from app.services.document_ingestion import DocumentIngestionError, DocumentIngestionService
from app.services.guest_generation import (
    GUEST_FILE_TYPES,
    GUEST_UPLOAD_BYTES,
    GuestGenerationResult,
    GuestQuotaExceeded,
    generate_guest_preview,
    guest_generation_budget,
)
from app.services.knowledge_context import KnowledgePreviewRequest, knowledge_context
from app.services.pdf_exporter import brd_draft_to_pdf
from app.services.uploaded_brd import issue_brd_receipt
from app.services.website_inspection import (
    WebsiteInspection,
    WebsiteInspectionError,
    WebsiteInspectionService,
    WebsiteRequest,
)

router = APIRouter(prefix="/api/workflow", tags=["Five-stage workflow"])


class ExecutionPlanRequest(SuiteRequest):
    request: GenerateRequest


Config = Annotated[Settings, Depends(get_settings)]
Pipeline = Annotated[MultiAgentTestPipeline, Depends(get_multi_agent_pipeline)]


@router.post("/guest-generation", include_in_schema=False)
async def guest_generation(
    request: Request, file: UploadFile, settings: Config, response: Response
) -> GuestGenerationResult:
    session = request.cookies.get(GUEST_COOKIE, "")
    expires = guest_session_expiry(session, settings)
    if expires is None:
        raise HTTPException(403, "Start a guest session to use this preview.")
    filename = file.filename or ""
    if Path(filename).suffix.casefold() not in GUEST_FILE_TYPES:
        raise HTTPException(422, "Upload a PDF or Word (.docx) document.")
    content = await file.read(GUEST_UPLOAD_BYTES + 1)
    if not content or len(content) > GUEST_UPLOAD_BYTES:
        raise HTTPException(422, "Upload a non-empty document no larger than 5 MB.")
    try:
        guest_generation_budget.reserve(session, expires)
        async with asyncio.timeout(90):
            result = await generate_guest_preview(filename, content, settings)
    except GuestQuotaExceeded as error:
        raise HTTPException(429, str(error)) from error
    except DocumentIngestionError as error:
        raise HTTPException(422, "Could not read requirements from this document.") from error
    except (CopilotGenerationError, ValueError, OSError) as error:
        raise HTTPException(503, "Guest generation could not be completed.") from error
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post("/intent", response_model=PromptIntent)
async def interpret_prompt(request: GenerateRequest, settings: Config) -> PromptIntent:
    with stage_operation("Understanding request", complete=False):
        try:
            return await PromptOrchestrator(settings).interpret(request)
        except CopilotGenerationError as error:
            raise HTTPException(503, str(error)) from error


@router.post("/requirements/website", response_model=WebsiteInspection)
async def inspect_website(request: WebsiteRequest, settings: Config) -> WebsiteInspection:
    with stage_operation("Website inspection"):
        try:
            return await WebsiteInspectionService().inspect(request, settings)
        except WebsiteInspectionError as error:
            raise HTTPException(422, str(error)) from error


@router.post("/knowledge-context")
async def preview_knowledge_context(
    request: KnowledgePreviewRequest, settings: Config
) -> dict[str, Any]:
    """Explain reference exposure without contacting a model or approving requirements."""
    try:
        return knowledge_context(request.request, request.stage, settings)
    except (OSError, ValueError) as error:
        raise HTTPException(422, "Knowledge context unavailable: " + str(error)) from error


@contextmanager
def stage_operation(label: str, *, complete: bool = True) -> Iterator[None]:
    """Expose live progress and cancellation for a workflow operation."""
    request_id = request_id_context.get()
    lifecycle_events.start(request_id)
    generation_cancellations.register(request_id, label)
    publish_lifecycle_event(label, "workflow_stage", "running", f"{label} started.")
    succeeded = False
    try:
        yield
        succeeded = True
        publish_lifecycle_event(label, "workflow_stage", "success", f"{label} finished.")
    except asyncio.CancelledError as error:
        publish_lifecycle_event(label, "workflow_stage", "failed", f"{label} cancelled.")
        raise HTTPException(499, f"{label} cancelled.") from error
    except Exception:
        publish_lifecycle_event(
            label, "workflow_stage", "failed", f"{label} failed. Review the operation status."
        )
        raise
    finally:
        generation_cancellations.unregister(request_id)
        if complete or not succeeded:
            lifecycle_events.complete(request_id)


@router.post("/requirements/document")
async def read_document(file: UploadFile, settings: Config) -> dict[str, str]:
    with stage_operation("Requirements processing", complete=False):
        content = await file.read(settings.max_upload_bytes + 1)
        try:
            document = await asyncio.to_thread(
                DocumentIngestionService(max_file_bytes=settings.max_upload_bytes).extract,
                file.filename or "document",
                content,
            )
        except DocumentIngestionError as error:
            raise HTTPException(422, str(error)) from error
        return {
            "description": document.text,
            "filename": document.filename,
            "uploaded_brd_receipt": issue_brd_receipt(document.text, settings),
        }


@router.post("/ba-review", response_model=BAReport)
async def ba_review(request: GenerateRequest, settings: Config) -> BAReport:
    with stage_operation("BA Agent review"):
        try:
            return await BusinessAnalystAgent(settings).review(request)
        except (CopilotGenerationError, RuntimeError, ValueError) as error:
            raise HTTPException(
                503, "BA review unavailable. Check provider access and retry."
            ) from error


@router.post("/validate-requirements", response_model=RequirementsReport)
async def validate_requirements(request: GenerateRequest, settings: Config) -> RequirementsReport:
    with stage_operation("Requirements validation"):
        return await RequirementsValidationAgent(settings).require(request)


@router.post("/brd/pdf")
async def download_brd_draft(
    text: Annotated[str, Form(min_length=1, max_length=50000)],
) -> Response:
    return Response(
        content=brd_draft_to_pdf(text),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="proposed-brd.pdf"'},
    )


@router.post("/stories", response_model=Stories)
async def create_stories(request: GenerateRequest, settings: Config) -> Stories:
    request_id = request_id_context.get()
    lifecycle_events.start(request_id)
    generation_cancellations.register(request_id, "story_generation")
    publish_lifecycle_event(
        "Story Agent", "create_stories", "running", "Creating stories from source requirements."
    )
    try:
        stories = await WorkflowAgent(settings).stories(request)
        publish_lifecycle_event(
            "Story Agent",
            "create_stories",
            "success",
            "Stories validated against source requirements and ready for review.",
        )
        return stories
    except asyncio.CancelledError as error:
        publish_lifecycle_event(
            "Story Agent", "create_stories", "failed", "Story generation cancelled by the user."
        )
        raise HTTPException(499, "Story generation cancelled.") from error
    except CopilotGenerationError as error:
        publish_lifecycle_event(
            "Story Agent",
            "create_stories",
            "failed",
            "Story generation failed. Retry from the requirements form.",
        )
        raise HTTPException(503, str(error)) from error
    except ValueError as error:
        publish_lifecycle_event(
            "Story Agent",
            "create_stories",
            "failed",
            "Story validation failed. Review the requirements and retry.",
        )
        raise HTTPException(422, str(error)) from error
    finally:
        generation_cancellations.unregister(request_id)
        lifecycle_events.complete(request_id)


@router.post("/test-plan", response_model=TestPlanResult)
async def draft_test_plan(request: TestPlanRequest, settings: Config) -> TestPlanResult:
    with stage_operation("Test planning"):
        try:
            return await WorkflowAgent(settings).test_plan(request)
        except CopilotGenerationError as error:
            raise HTTPException(503, str(error)) from error
        except (OSError, ValueError) as error:
            raise HTTPException(422, str(error)) from error


@router.post("/scenarios", response_model=Scenarios)
async def create_scenarios(request: StoryHandoff, settings: Config) -> Scenarios:
    with stage_operation("Scenario generation"):
        try:
            return await WorkflowAgent(settings).scenarios(request)
        except CopilotGenerationError as error:
            raise HTTPException(503, str(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error


@router.post("/test-cases")
async def create_cases(request: ScenarioHandoff, pipeline: Pipeline) -> dict[str, Any]:
    with stage_operation("Test case generation"):
        try:
            batches = test_case_batches(request)
            suites: list[TestSuite] = []
            for index, batch in enumerate(batches, start=1):
                if len(batches) > 1:
                    publish_lifecycle_event(
                        "Test Case Agent",
                        "generate_test_case_batch",
                        "running",
                        f"Generating batch {index} of {len(batches)} "
                        f"for {len(batch.scenarios.scenarios)} reviewed scenarios.",
                    )
                source = test_case_request(batch)
                result = await pipeline.run(source)
                suite = link_story_coverage(batch, result.suite)
                missing = missing_scenario_ids(batch, suite)
                if not missing:
                    suites.append(suite)
                    continue
                suites.extend(await repair_scenario_coverage(batch, suite, missing, pipeline))
            combined = suites[0] if len(suites) == 1 else combine_test_case_batches(suites)
            remaining = missing_scenario_ids(request, combined)
            if remaining:
                message = "Generated cases still lack story/scenario coverage for: " + ", ".join(
                    sorted(remaining)
                )
                publish_lifecycle_event("Workflow coverage", "validation_basis", "failed", message)
                raise ValueError(message)
            publish_lifecycle_event(
                "Workflow coverage",
                "validation_basis",
                "passed",
                f"All {len(request.scenarios.scenarios)} reviewed scenarios have linked cases.",
            )
            source_request = source if len(batches) == 1 else request.request
            validation = (
                result.validation
                if len(suites) == 1 and combined == result.suite
                else TestCaseValidatorAgent().validate(source_request, combined)
            )
            return {"suite": combined, "validation": validation, "source_request": source_request}
        except ValidationError as error:
            raise HTTPException(
                422,
                "The reviewed stage handoff contains invalid fields. Review stories and "
                "scenarios, then try again.",
            ) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except CopilotGenerationError as error:
            raise HTTPException(503, str(error)) from error


def missing_scenario_ids(handoff: ScenarioHandoff, suite: TestSuite) -> set[str]:
    covered = {ref for case in suite.test_cases for ref in case.acceptance_criteria_covered}
    return {scenario.id for scenario in handoff.scenarios.scenarios} - covered


def link_story_coverage(handoff: ScenarioHandoff, suite: TestSuite) -> TestSuite:
    owners = {scenario.id: scenario.story_id for scenario in handoff.scenarios.scenarios}
    cases = []
    for case in suite.test_cases:
        refs = list(case.acceptance_criteria_covered)
        for ref in case.acceptance_criteria_covered:
            scenario_id = ref.strip().upper()
            if scenario_id in owners:
                refs.extend((scenario_id, owners[scenario_id]))
        cases.append(
            case.model_copy(update={"acceptance_criteria_covered": list(dict.fromkeys(refs))})
        )
    if cases == suite.test_cases:
        return suite
    return suite.model_copy(update={"test_cases": cases, "memory_key": None})


async def repair_scenario_coverage(
    batch: ScenarioHandoff, suite: TestSuite, missing: set[str], pipeline: MultiAgentTestPipeline
) -> list[TestSuite]:
    publish_lifecycle_event(
        "Workflow coverage",
        "validation_basis",
        "pending",
        f"Generating cases for {len(missing)} uncovered scenarios: {', '.join(sorted(missing))}.",
    )
    subset = select_test_scenarios(
        batch, [scenario for scenario in batch.scenarios.scenarios if scenario.id in missing]
    )
    repair_source = subset.request.model_copy(
        update={
            "additional_context": subset.request.additional_context
            + "\n\nCOVERAGE REPAIR: Generate cases only for the supplied reviewed scenarios. "
            "Return each supplied SC-ID verbatim in acceptance_criteria_covered."
        }
    )
    recovered = [suite]
    for group in test_case_batches(
        subset.model_copy(update={"request": repair_source}), max_scenarios=4
    ):
        result = await pipeline.run(test_case_request(group))
        ids = {scenario.id for scenario in group.scenarios.scenarios}
        repaired = link_story_coverage(group, result.suite)
        linked_cases = [
            case
            for case in repaired.test_cases
            if ids.intersection(case.acceptance_criteria_covered)
        ]
        if linked_cases:
            recovered.append(repaired.model_copy(update={"test_cases": linked_cases}))
    return recovered


def combine_test_case_batches(suites: list[TestSuite]) -> TestSuite:
    cases = [case for suite in suites for case in suite.test_cases]
    return suites[0].model_copy(
        update={
            "test_cases": [
                case.model_copy(update={"id": f"TC-{index:03d}"})
                for index, case in enumerate(cases, start=1)
            ],
            "assumptions": list(
                dict.fromkeys(note for suite in suites for note in suite.assumptions)
            ),
            "coverage_notes": list(
                dict.fromkeys(note for suite in suites for note in suite.coverage_notes)
            ),
            "memory_key": None,
        }
    )


def execution_plan(request: ExecutionPlanRequest, settings: Settings) -> dict[str, Any]:
    project = Path(settings.automation_project_path).resolve()
    root = Path.cwd().resolve()
    if root not in project.parents or not project.is_file() or project.suffix != ".csproj":
        return {
            "ready": False,
            "cases": [],
            "reason": "Configure an approved ReqnRoll project first.",
        }
    validation = TestCaseValidatorAgent().validate(request.request, request.suite)
    try:
        expected = ContextConverterAgent()._feature(request.suite).decode().strip()
    except ValueError as error:
        return {"ready": False, "cases": [], "reason": str(error)}
    generated_cases = [
        {
            "feature_file": "Features/generated.feature",
            "feature": request.suite.feature_name,
            "scenario": match.group(1),
            "status": "not-run",
        }
        for match in re.finditer(r"^\s*Scenario(?: Outline)?:\s*(.+)$", expected, re.MULTILINE)
    ]
    if settings.is_production:
        return {
            "ready": False,
            "cases": generated_cases,
            "reason": "Download the generated pack for reviewed execution in isolated CI. "
            "Production repository checks run only the prebuilt suite.",
        }
    cases = []
    matched = False
    for path in sorted((project.parent / "Features").rglob("*.feature")):
        if project.parent not in path.resolve().parents or path.stat().st_size > 1_000_000:
            continue
        content = path.read_text(encoding="utf-8-sig")
        matched = matched or content.strip() == expected
        feature = re.search(r"^\s*Feature:\s*(.+)$", content, re.MULTILINE)
        for match in re.finditer(r"^\s*Scenario(?: Outline)?:\s*(.+)$", content, re.MULTILINE):
            cases.append(
                {
                    "feature_file": str(path.relative_to(project.parent)),
                    "feature": feature.group(1) if feature else path.stem,
                    "scenario": match.group(1),
                    "status": "not-run",
                }
            )
    ready = matched and validation.passed and bool(cases)
    return {
        "ready": ready,
        "cases": cases if ready else generated_cases,
        "project": str(project.relative_to(root)),
        "reason": "Run all features in this configured project; outlines expand into example cases."
        if ready
        else "Generate and install the approved automation pack in the configured ReqnRoll "
        "project, including bindings and input data. Its feature must match this suite exactly "
        "and the suite must pass the Quality Gate.",
    }


@router.post("/execution-plan")
async def get_execution_plan(request: ExecutionPlanRequest, settings: Config) -> dict[str, Any]:
    with stage_operation("Execution planning"):
        await RequirementsValidationAgent(settings).require(request.request)
        return execution_plan(request, settings)


@router.post("/execute")
async def execute(request: ExecutionPlanRequest, settings: Config) -> Any:
    with stage_operation("Test execution"):
        await RequirementsValidationAgent(settings).require(request.request)
        plan = execution_plan(request, settings)
        if not plan["ready"]:
            raise HTTPException(422, plan["reason"])
        return await run_configured_bdd(
            AutomationRunRequest(), settings, scope="configured-feature-project"
        )


@router.post("/validate-stories")
async def validate_stories(request: StoryHandoff) -> StoryHandoff:
    return request


@router.post("/jira-stories")
async def publish_stories(request: JiraStoriesRequest, settings: Config) -> dict[str, Any]:
    try:
        return {"results": await JiraClient(settings).create_stories(request)}
    except RuntimeError as error:
        raise HTTPException(503, str(error)) from error


@router.post("/validate-scenarios")
async def validate_scenarios(request: ScenarioHandoff) -> ScenarioHandoff:
    return request
