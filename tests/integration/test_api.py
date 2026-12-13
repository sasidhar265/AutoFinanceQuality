import asyncio
import io
import zipfile

from fastapi.testclient import TestClient

from app.api.dependencies import get_multi_agent_pipeline, get_test_generation_service
from app.core.config import Settings, get_settings
from app.core.observability import request_id_context, ui_log_handler
from app.main import app, business_rules_from_document_text, log_operation_failure
from app.schemas.models import ExecutionMode, GenerateRequest
from app.schemas.models import TestCase as Case
from app.schemas.models import TestCategory as Category
from app.schemas.models import TestStep as Step
from app.schemas.models import TestSuite as Suite

client = TestClient(app)


def test_step_definition_download_preserves_separate_sources() -> None:
    files = [
        {"path": "StepDefinitions/ExampleStepDefinition.cs", "content": "// bindings"},
        {"path": "TestContext/testcontext.cs", "content": "// helper"},
    ]
    response = client.post("/api/step-definitions/download", json={"files": files})
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == [file["path"] for file in files]
        for file in files:
            assert archive.read(file["path"]).decode() == file["content"]


def test_step_definition_download_rejects_unsafe_and_duplicate_paths() -> None:
    for paths in [["../Steps.cs"], ["/Steps.cs"], ["Steps.cs", "Steps.cs"]]:
        response = client.post(
            "/api/step-definitions/download",
            json={
                "files": [{"path": path, "content": "// source"} for path in paths],
            },
        )
        assert response.status_code == 422


def test_step_definition_download_rejects_old_placeholder_artifacts() -> None:
    response = client.post(
        "/api/step-definitions/download",
        json={
            "files": [
                {
                    "path": "StepDefinitions/ExampleStepDefinition.cs",
                    "content": "public class Steps { public void Setup() { "
                    "throw new NotImplementedException(); } }",
                }
            ]
        },
    )
    assert response.status_code == 422
    assert "Regenerate complete C# files" in response.json()["detail"]
    assert response.headers["content-type"] != "application/zip"


def test_frontend_assets_are_served() -> None:
    stylesheet = client.get("/static/styles/index.css")
    script = client.get("/static/scripts/index.js")

    assert stylesheet.status_code == 200
    assert "text/css" in stylesheet.headers["content-type"]
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]


def test_login_page_presents_ai_test_generation_workspace(monkeypatch) -> None:
    monkeypatch.setattr("app.main.settings_at_startup", Settings(browser_login_required=True))
    response = client.get("/login")

    assert response.status_code == 200
    assert 'id="login-form"' in response.text
    assert "Every journey starts with a confident quote." in response.text
    assert "automobile finance testing workspace" in " ".join(response.text.split())
    assert 'src="/static/scripts/login.js?v=20260902-login-feedback"' in response.text
    assert 'id="auth-overlay"' in response.text
    assert 'id="dismiss-auth-error"' in response.text
    assert 'id="password-toggle"' in response.text
    assert 'id="forgot-password"' in response.text
    assert 'aria-label="Show password"' in response.text
    assert 'id="theme-gear"' not in response.text
    assert 'id="theme-menu"' not in response.text
    assert 'data-theme-option="light"' not in response.text
    assert 'data-theme-option="dark"' not in response.text
    assert 'data-theme-option="system"' not in response.text
    assert "/static/scripts/theme.js?" in response.text
    assert "styles/login-feedback.css?v=20260923-guest-entry" in response.text


def test_home_has_format_radios_and_generation_timer() -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store, max-age=0"
    assert "Risk categories" not in response.text
    assert "Automation / manual" not in response.text
    assert "Sole AI runtime" not in response.text
    assert "Execution topology" not in response.text
    assert 'id="output-target"' in response.text
    assert '<option value="manual">Manual functional tests</option>' in response.text
    assert "Normal steps" not in response.text
    automation_option = (
        '<option value="automation" selected>Automated tests (BDD / Gherkin)</option>'
    )
    assert automation_option in response.text
    assert '<option value="both">Manual + automated tests</option>' in response.text
    assert 'id="timer" role="timer"' in response.text
    assert 'id="download-feature"' in response.text
    assert 'id="generate-step-definitions"' in response.text
    assert 'id="step-definition-files"' in response.text
    assert 'id="download-step-definitions"' in response.text
    assert 'id="view-feature"' in response.text
    assert 'id="pdf"' in response.text
    assert 'id="suite-download-cs"' in response.text
    assert 'id="feature-file-view"' in response.text
    assert 'id="cs-download-dialog"' in response.text
    assert 'id="stop-generation"' in response.text
    assert 'id="publish-panel"' not in response.text
    assert 'id="business-rules"' in response.text
    assert 'id="business-rules-file"' in response.text
    assert 'id="source-state"' in response.text
    assert 'id="jira-source-key"' in response.text
    assert 'id="add-requirement-source"' in response.text
    assert 'id="requirement-source-menu"' in response.text
    assert 'id="show-jira-link"' in response.text
    assert 'id="jira-link-panel"' in response.text
    assert 'id="generation-overlay"' in response.text
    assert 'id="cancel-generation-overlay"' in response.text
    assert 'id="generation-llm-provider"' in response.text
    assert 'id="generation-llm-model"' in response.text
    assert 'id="generation-llm-auth"' in response.text
    assert 'id="generation-background-state"' in response.text
    assert 'id="generation-background-events"' in response.text
    assert 'id="generation-agent"' not in response.text
    assert 'id="llm-model"' in response.text
    assert 'data-access="checking"' in response.text
    assert 'id="refresh-llm-models"' in response.text
    assert 'value="gpt-5.3-codex"' not in response.text
    assert 'id="model-access-overlay"' in response.text
    assert 'id="close-model-access"' in response.text
    assert 'aria-label="Close model access details"' in response.text
    assert 'id="save-business-rules"' in response.text
    assert "Rules are saved for the active domain profile" in response.text
    assert 'id="automation-language"' in response.text
    assert 'id="work-dashboard"' in response.text
    assert 'id="agent-workspace"' in response.text
    assert 'id="suite-view-menu"' in response.text
    assert 'id="suite-download-menu"' in response.text
    assert 'class="panel agent-workspace workspace-page-panel"' in response.text
    assert 'class="panel agent-workspace hidden"' not in response.text
    assert 'id="generate-data"' not in response.text
    assert 'id="stlc-workspace"' not in response.text
    assert 'id="stlc-cycle-form"' not in response.text
    assert 'id="execution-dashboard"' not in response.text
    assert 'id="defects-dashboard"' not in response.text
    assert 'id="summarize-execution"' not in response.text
    assert 'id="draft-defects"' not in response.text
    assert 'id="metrics-dashboard"' in response.text
    assert "Business Rules Agent" in response.text
    assert "Bug Reporter Agent" not in response.text
    assert "STLC reporting" in response.text
    assert 'class="suite-approval"' in response.text
    assert 'id="context"' not in response.text
    assert "/static/scripts/theme.js?" in response.text
    assert 'src="/static/scripts/index.js?v=' in response.text
    assert 'id="generate" type="submit" disabled' in response.text
    assert 'href="/static/styles/index.css?v=' in response.text
    assert 'id="theme-gear"' not in response.text
    assert 'id="theme-menu"' not in response.text
    assert 'data-theme-option="light"' not in response.text
    assert 'data-theme-option="dark"' not in response.text
    assert 'data-theme-option="system"' not in response.text
    assert 'id="accept-selected"' in response.text
    assert 'id="accepted-by"' in response.text
    assert 'id="reviewer-error" role="alert"' in response.text
    assert 'id="notification-bell"' in response.text
    assert 'id="notification-panel"' in response.text
    assert 'id="notification-list"' in response.text
    assert 'id="knowledge-notice-overlay"' in response.text
    assert 'id="close-knowledge-notice"' in response.text
    assert 'id="profile-toggle"' in response.text
    assert 'id="profile-panel"' in response.text
    assert 'class="profile-signout" id="logout"' in response.text
    assert 'id="accepted-manual-format"' not in response.text
    assert 'id="acceptance-receipt"' in response.text
    assert 'class="suite-jira"' in response.text
    assert "↗ Jira" in response.text
    assert 'id="jira-key-error" role="alert"' in response.text
    assert 'href="/documentation#integrations"' not in response.text
    assert 'id="runtime-health"' in response.text
    assert 'id="server-location"' in response.text
    assert 'id="active-agent"' in response.text
    assert 'id="model-name"' in response.text
    assert 'id="llm-details"' in response.text
    assert 'id="agent-details"' in response.text
    assert 'id="orchestration-details"' in response.text
    assert 'id="live-agent-events"' in response.text
    assert 'id="live-agent-feed-state"' in response.text
    assert "Model-directed coordinator" in response.text
    assert "AgentRuntime" in response.text
    assert "Copilot SDK + CLI" in response.text
    assert 'href="/logs"' in response.text


def test_business_rule_document_text_replaces_overlay_with_stable_ids() -> None:
    rules = business_rules_from_document_text(
        "Business rules\nBR-SEC-01: Require a signed token\nReject expired sessions"
    )

    assert [(rule.id, rule.description) for rule in rules] == [
        ("BR-UPLOAD-001", "Business rules"),
        ("BR-SEC-01", "Require a signed token"),
        ("BR-UPLOAD-003", "Reject expired sessions"),
    ]


def test_logs_page_has_search_and_navigation() -> None:
    response = client.get("/logs")
    assert response.status_code == 200
    assert 'id="log-reference"' in response.text
    assert 'id="search-logs"' in response.text
    assert 'href="/documentation"' in response.text
    assert 'id="theme-gear"' not in response.text
    assert "/static/scripts/theme.js?" in response.text


def test_documentation_page_is_not_cached() -> None:
    response = client.get("/documentation")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store, max-age=0"
    assert "How the application works" in response.text
    assert "/api/step-definitions/reqnroll" in response.text
    assert 'id="theme-gear"' not in response.text
    assert 'id="profile-toggle"' in response.text
    assert 'class="profile-signout" id="logout"' in response.text
    assert 'href="/static/styles/documentation.css?v=20260912-clear-guide"' in response.text
    assert 'src="/static/scripts/documentation.js?v=' in response.text
    assert "/static/scripts/theme.js?" in response.text


def test_logs_can_be_searched_by_failure_reference_id() -> None:
    reference_id = "test-failure-reference-guid"
    failed = client.get("/api/not-found", headers={"X-Request-ID": reference_id})

    assert failed.status_code == 404
    assert failed.headers["x-request-id"] == reference_id

    response = client.get("/api/logs", params={"request_id": reference_id})
    assert response.status_code == 200
    entries = response.json()["entries"]
    assert len(entries) == 1
    assert entries[0]["request_id"] == reference_id
    assert entries[0]["level"] == "WARNING"
    assert "status=404" in entries[0]["message"]


def test_failure_logs_include_payload_free_technical_details() -> None:
    reference_id = "detailed-failure-guid"
    token = request_id_context.set(reference_id)
    try:
        try:
            raise ValueError("private submitted requirement")
        except ValueError as error:
            log_operation_failure("test_operation", 502, error)
    finally:
        request_id_context.reset(token)

    entry = ui_log_handler.search(request_id=reference_id)[0]
    assert "operation=test_operation" in entry["message"]
    assert "status=502" in entry["message"]
    assert "error_type=ValueError" in entry["message"]
    assert "ValueError" in entry["exception"]
    assert "test_failure_logs_include_payload_free_technical_details" in entry["exception"]
    assert "private submitted requirement" not in entry["exception"]


def test_health_reports_configuration() -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["execution_host"] == "local-fastapi-uvicorn"
    assert response.json()["active_agent"] == "Resilient AI Test Designer"
    assert response.json()["agent_runtime_id"] == "automatic-fallback"
    assert response.json()["copilot_model"] == "claude-haiku-4.5"
    assert response.json()["openai_model"] == "gpt-5.4"
    assert "gemini_model" in response.json()
    assert isinstance(response.json()["gemini_configured"], bool)
    assert "gemini_api_key" not in response.json()
    assert response.json()["codex_model"] == "gpt-6-astra"
    assert response.json()["agent_profile"] == "auto-finance-quotation"
    assert response.json()["organizational_memory"] == "enabled"
    assert isinstance(response.json()["organizational_memory_entries"], int)


def test_model_access_endpoint_returns_permission_and_quota(monkeypatch) -> None:
    async def inspect(settings, model):
        assert model == "gpt-5.3-codex"
        return {
            "model": model,
            "display_name": "GPT-5.3-Codex",
            "available": True,
            "policy": "enabled",
            "billing_multiplier": 1,
            "quota": {"remaining_percentage": 75},
            "can_use": True,
            "reason": "Available",
        }

    monkeypatch.setattr("app.main.inspect_model_access", inspect)
    response = client.get("/api/llm/models/gpt-5.3-codex/access")

    assert response.status_code == 200
    assert response.json()["can_use"] is True
    assert response.json()["quota"]["remaining_percentage"] == 75


def test_model_access_endpoint_rejects_unlisted_model() -> None:
    response = client.get("/api/llm/models/not-approved/access")

    assert response.status_code == 422


def test_health_reports_disabled_memory_and_configured_jira() -> None:
    app.dependency_overrides[get_settings] = lambda: Settings(
        organizational_memory_enabled=False,
        jira_base_url="https://example.atlassian.net",
        jira_email="tester@example.com",
        jira_api_token="test-token",
    )
    try:
        response = client.get("/api/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["organizational_memory"] == "disabled"
    assert response.json()["organizational_memory_entries"] == 0
    assert response.json()["jira_configured"] is True


def test_cancel_endpoint_reports_unknown_generation() -> None:
    response = client.post("/api/generation/not-active/cancel")

    assert response.status_code == 200
    assert response.json() == {"request_id": "not-active", "cancelled": False}


def test_generation_lifecycle_events_are_incremental_and_payload_free() -> None:
    from app.core.observability import lifecycle_events

    request_id = "lifecycle-test-request"
    lifecycle_events.start(request_id)
    lifecycle_events.publish(
        request_id,
        "Quality Gate",
        "validate_suite",
        "passed",
        "Validated 4 cases with score 100/100.",
    )
    lifecycle_events.complete(request_id)

    response = client.get(f"/api/generation/{request_id}/events", params={"after": 0})
    incremental = client.get(f"/api/generation/{request_id}/events", params={"after": 1})

    assert response.status_code == 200
    assert response.json()["complete"] is True
    assert response.json()["events"][0]["agent"] == "Quality Gate"
    assert response.json()["events"][0]["summary"] == "Validated 4 cases with score 100/100."
    assert incremental.json()["events"] == []


def test_http_baseline_security_and_correlation_headers() -> None:
    response = client.get("/api/health", headers={"X-Request-ID": "qe-check-123"})

    assert response.headers["x-request-id"] == "qe-check-123"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"


def test_agents_endpoint_lists_functional_pipeline_in_order() -> None:
    response = client.get("/api/agents")
    assert response.status_code == 200
    agents = response.json()
    assert len(agents) == 22
    assert [agent["kind"] for agent in agents] == [
        "input",
        "business-rules",
        "validator",
        "validator",
        "story-generator",
        "scenario-generator",
        "knowledge",
        "orchestrator",
        "decision",
        "manual-test-generator",
        "manual-testing-specialist",
        "automation-test-generator",
        "validator",
        "context-converter",
        "output",
        "test-storage",
        "test-data",
        "execution",
        "execution",
        "automation-test-generator",
        "bug-reporter",
        "metrics",
    ]
    assert agents[17]["id"] == "execution-agent"
    assert agents[18]["id"] == "automation-execution-agent"
    assert agents[7]["runtime"] == "local-orchestrator"
    assert agents[8]["runtime"] == "local-router"
    assert agents[7]["instruction_file"] == ".github/agents/autofinancequality-coordinator.agent.md"
    assert agents[8]["instruction_file"] == ".github/agents/reqforge.agent.md"
    assert agents[13]["instruction_file"] == ".github/agents/context-converter.agent.md"
    assert agents[14]["runtime"] == "local-sqlite"


def test_documentation_page_describes_agents_and_use_cases() -> None:
    home = client.get("/")
    assert 'href="/documentation"' in home.text

    response = client.get("/documentation")
    assert response.status_code == 200
    assert "Agents and responsibilities" in response.text
    assert "Where to find each feature" in response.text
    assert "GET /api/agents" in response.text
    assert "Documents and images" in response.text
    assert "View, download and share" in response.text
    assert "Understand execution results" in response.text
    assert 'href="/#agent-workspace"' not in response.text
    assert 'id="company-documents"' in response.text
    assert 'data-document="requirements"' in response.text


def test_company_documents_are_available_through_allowlisted_api() -> None:
    response = client.get("/api/documentation/company/requirements")
    assert response.status_code == 200
    document = response.json()
    assert document["id"] == "requirements"
    assert document["title"] == "Company solution requirements"
    assert "## 3. Functional requirements" in document["content"]

    missing = client.get("/api/documentation/company/not-allowed")
    assert missing.status_code == 404


def test_generate_validates_short_input() -> None:
    response = client.post("/api/generate", json={"description": "short"})
    assert response.status_code == 422


class StubGenerationService:
    async def generate(self, request) -> Suite:
        return Suite(
            feature_name="Basket",
            output_format=request.output_format,
            test_cases=[
                Case(
                    id="TC-001",
                    title="Add item",
                    objective="Add an available item",
                    category=Category.CRITICAL,
                    priority="P0",
                    execution_mode=ExecutionMode.AUTOMATION,
                    feasibility_reason="Repeatable flow with observable application state",
                    steps=[Step(action="Add an item", expected_result="Item is in basket")],
                )
            ],
        )

    async def expand(self, expansion) -> Suite:
        return await self.generate(expansion.request)

    async def convert(self, request) -> Suite:
        return await self.generate(request)


def test_bdd_format_returns_gherkin_scenarios(monkeypatch) -> None:
    app.dependency_overrides[get_test_generation_service] = lambda: StubGenerationService()
    app.dependency_overrides[get_settings] = lambda: Settings()
    try:
        response = client.post(
            "/api/generate",
            json={
                "description": "As a customer, I want to add an item to my basket.",
                "output_format": "bdd",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    suite = response.json()
    assert suite["output_format"] == "bdd"


def test_copilot_provider_supports_background_expansion_contract(monkeypatch) -> None:
    app.dependency_overrides[get_test_generation_service] = lambda: StubGenerationService()
    app.dependency_overrides[get_settings] = lambda: Settings()
    try:
        response = client.post(
            "/api/generate/expand",
            json={
                "request": {"description": "As a customer, I want to update my delivery address."},
                "existing_titles": ["Update a valid delivery address"],
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["test_cases"]


def test_document_pipeline_extracts_generates_and_validates(monkeypatch) -> None:
    from types import SimpleNamespace

    from app.agents.test_case_validator import ValidationReport
    from app.services.document_ingestion import ExtractedDocument

    captured_rules = []
    captured_manual_types = []

    class StubPipeline:
        async def run_document(
            self,
            filename,
            content,
            additional_context,
            output_format,
            business_rules=None,
            manual_testing_type="api",
            generation_target="auto",
            llm_model="organization-default",
        ):
            captured_rules.extend(business_rules or [])
            captured_manual_types.append(manual_testing_type)
            request = type("Request", (), {"output_format": output_format})()
            return SimpleNamespace(
                source_request=GenerateRequest(
                    description="AC-1: Customer can add an available item to the basket"
                ),
                document=ExtractedDocument(
                    filename,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "AC-1: Customer can add an available item to the basket",
                ),
                suite=await StubGenerationService().generate(request),
                validation=ValidationReport(
                    passed=True,
                    score=100,
                    acceptance_criteria_total=1,
                    acceptance_criteria_covered=1,
                ),
            )

    app.dependency_overrides[get_multi_agent_pipeline] = lambda: StubPipeline()
    try:
        response = client.post(
            "/api/generate/document",
            files={
                "file": (
                    "requirements.xlsx",
                    b"representative workbook bytes",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            data={
                "output_format": "normal",
                "generation_target": "manual",
                "manual_testing_type": "database",
                "business_rules": (
                    "BR-CUSTOM-001: Reject expired campaigns\n"
                    "BR-CUSTOM-002: Preserve the correlation ID"
                ),
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    result = response.json()
    assert result["filename"] == "requirements.xlsx"
    assert result["extracted_characters"] > 0
    assert result["suite"]["test_cases"][0]["id"] == "TC-001"
    assert result["validation"]["score"] <= 100
    assert [rule.id for rule in captured_rules] == ["BR-CUSTOM-001", "BR-CUSTOM-002"]
    assert captured_manual_types[0] == "database"


def test_document_generation_rejects_duplicate_business_rule_ids() -> None:
    response = client.post(
        "/api/generate/document",
        files={"file": ("requirements.pdf", b"document bytes", "application/pdf")},
        data={
            "business_rules": (
                "BR-CUSTOM-001: Reject expired campaigns\n"
                "BR-CUSTOM-001: Preserve the correlation ID"
            )
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Business rule BR-CUSTOM-001 is duplicated."


def test_jira_rejects_unknown_selected_case_id_before_publish(monkeypatch) -> None:
    app.dependency_overrides[get_test_generation_service] = lambda: StubGenerationService()
    app.dependency_overrides[get_settings] = lambda: Settings()
    try:
        generated = client.post(
            "/api/generate",
            json={"description": "As a user, I want to update my profile."},
        ).json()
        response = client.post(
            "/api/jira/publish",
            json={
                "issue_key": "QA-123",
                "suite": generated,
                "selected_case_ids": ["TC-NOT-PRESENT"],
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
    assert "Unknown selected test case IDs" in response.json()["detail"]


def test_context_converter_endpoint_requires_passing_validation() -> None:
    suite = StubGenerationService()
    generated = asyncio.run(suite.generate(type("Request", (), {"output_format": "normal"})()))
    payload = {
        "suite": generated.model_dump(mode="json"),
        "validation": {
            "passed": False,
            "score": 70,
            "acceptance_criteria_total": 1,
            "acceptance_criteria_covered": 0,
            "findings": [],
        },
    }

    response = client.post("/api/context-converter/xlsx", json=payload)

    assert response.status_code == 422
    assert "quality-gate-approved" in response.json()["detail"]


def test_automation_document_downloads_are_rejected_by_server():
    source = Suite(
        feature_name="Automation",
        test_cases=[
            Case(
                id="AUTO-1",
                title="Status",
                objective="Verify response status",
                category=Category.SMOKE,
                priority="P1",
                execution_mode=ExecutionMode.AUTOMATION,
                feasibility_reason="API test",
                steps=[Step(action="Send request", expected_result="HTTP 200")],
                gherkin="Scenario: Status\n Then the response status is 200",
            )
        ],
    )
    payload = {
        "suite": source.model_dump(mode="json"),
        "validation": {
            "passed": True,
            "score": 100,
            "acceptance_criteria_total": 0,
            "acceptance_criteria_covered": 0,
        },
    }
    for format in ["xlsx", "pdf", "csv", "json"]:
        response = client.post(f"/api/context-converter/{format}", json=payload)
        assert response.status_code == 422
        assert ".feature or .cs" in response.json()["detail"]
    response = client.post("/api/export/csv", json=payload["suite"])
    assert response.status_code == 422
    assert ".feature or .cs" in response.json()["detail"]
    source.test_cases[0].execution_mode = ExecutionMode.MANUAL
    source.test_cases[0].gherkin = None
    response = client.post("/api/export/csv", json=source.model_dump(mode="json"))
    assert response.status_code == 200


def test_bindings_endpoint_returns_only_one_cs_file(monkeypatch):
    from unittest.mock import AsyncMock

    from app.agents.reqnroll_step_definition_agent import ReqnRollStepDefinitionAgent

    full_pack = AsyncMock(side_effect=AssertionError("Full pack must be an explicit request"))
    monkeypatch.setattr(ReqnRollStepDefinitionAgent, "generate", full_pack)
    payload = {
        "suite": {
            "feature_name": "Quotes",
            "test_cases": [
                {
                    "id": "AUTO-1",
                    "title": "Quote",
                    "objective": "Verify quote response",
                    "category": "smoke",
                    "priority": "P1",
                    "execution_mode": "automation",
                    "feasibility_reason": "API test",
                    "steps": [{"action": "Request quote", "expected_result": "Quote returned"}],
                    "gherkin": (
                        "Scenario: Quote\n When a quote is requested\n Then a quote is returned"
                    ),
                }
            ],
        },
        "validation": {
            "passed": True,
            "score": 100,
            "acceptance_criteria_total": 0,
            "acceptance_criteria_covered": 0,
        },
    }
    response = client.post("/api/step-definitions/bindings", json=payload)
    assert response.status_code == 200
    artifact = response.json()
    assert len(artifact["files"]) == 1
    assert "PendingStepException" in artifact["files"][0]["content"]
    full_pack.assert_not_awaited()
    # Binding stubs must never be mistaken for a complete, validated implementation pack.
    assert client.post("/api/step-definitions/download", json=artifact).status_code == 422
    payload["validation"]["passed"] = False
    assert client.post("/api/step-definitions/bindings", json=payload).status_code == 422


def test_model_picker_inventory_endpoint(monkeypatch):
    from unittest.mock import AsyncMock

    options = [{"model": "codex", "display_name": "Codex CLI", "can_use": True}]
    monkeypatch.setattr("app.main.available_model_options", AsyncMock(return_value=options))
    response = client.get("/api/llm/models")
    assert response.status_code == 200
    assert response.json() == {"models": options}


def test_full_pack_can_be_cancelled_and_unregisters_request(monkeypatch) -> None:
    from httpx import ASGITransport, AsyncClient

    from app.agents.reqnroll_step_definition_agent import ReqnRollStepDefinitionAgent

    async def exercise() -> None:
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def generate(self, request):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        monkeypatch.setattr(ReqnRollStepDefinitionAgent, "generate", generate)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            task = asyncio.create_task(
                ac.post(
                    "/api/step-definitions/reqnroll",
                    headers={"X-Request-ID": "cancel-full-pack-test"},
                    json={
                        "suite": {
                            "feature_name": "Quotes",
                            "test_cases": [
                                {
                                    "id": "TC-001",
                                    "title": "Quote",
                                    "objective": "Verify quote",
                                    "category": "smoke",
                                    "priority": "P1",
                                    "execution_mode": "automation",
                                    "feasibility_reason": "API test",
                                    "steps": [
                                        {
                                            "action": "Request quote",
                                            "expected_result": "Quote returned",
                                        }
                                    ],
                                }
                            ],
                        },
                        "validation": {
                            "passed": True,
                            "score": 100,
                            "acceptance_criteria_total": 0,
                            "acceptance_criteria_covered": 0,
                        },
                    },
                )
            )
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                response = await ac.post("/api/generation/cancel-full-pack-test/cancel")
                assert response.json()["cancelled"] is True
                result = await asyncio.wait_for(task, timeout=5)
                assert result.status_code == 499
                assert result.json()["detail"] == "Full C# pack generation cancelled."
                assert stopped.is_set()
                response = await ac.post("/api/generation/cancel-full-pack-test/cancel")
                assert response.json()["cancelled"] is False
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(exercise())
