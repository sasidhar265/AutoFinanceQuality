from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class TestCategory(StrEnum):
    CRITICAL = "critical"
    SMOKE = "smoke"
    SANITY = "sanity"
    REGRESSION = "regression"


class TestFormat(StrEnum):
    NORMAL = "normal"
    BDD = "bdd"


class ExecutionMode(StrEnum):
    AUTOMATION = "automation"
    MANUAL = "manual"


class GenerationTarget(StrEnum):
    """Specialist generation route requested by the caller."""

    AUTO = "auto"
    MANUAL = "manual"
    AUTOMATION = "automation"
    BOTH = "both"


class ManualTestingType(StrEnum):
    """Human-led test discipline requested for the manual specialist."""

    API = "api"
    UI = "ui"
    PERFORMANCE = "performance"
    DATABASE = "database"


class LlmModel(StrEnum):
    """Allowlisted provider routes and Copilot models exposed to callers."""

    AUTO_FALLBACK = "auto-fallback"
    OPENAI = "openai"
    GEMINI = "gemini"
    CODEX = "codex"
    ORGANIZATION_DEFAULT = "organization-default"
    AUTO = "auto"
    CLAUDE_HAIKU_4_5 = "claude-haiku-4.5"
    GPT_5_3_CODEX = "gpt-5.3-codex"
    GPT_5_4 = "gpt-5.4"


class GenerationSource(StrEnum):
    COPILOT = "copilot"
    OPENAI = "openai"
    GEMINI = "gemini"
    CODEX = "codex"
    ORGANIZATIONAL_MEMORY = "organizational-memory"


class ExportFormat(StrEnum):
    CSV = "csv"
    EXCEL = "xlsx"
    JSON = "json"
    FEATURE = "feature"
    PDF = "pdf"


class ManualArtifactFormat(StrEnum):
    CSV = "csv"
    EXCEL = "xlsx"


class ExecutionStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    BLOCKED = "blocked"
    NOT_RUN = "not-run"


class BusinessRule(BaseModel):
    id: str = Field(pattern=r"^BR-[A-Za-z0-9_-]+$")
    description: str = Field(min_length=3, max_length=2_000)


class TestStep(BaseModel):
    action: str = Field(min_length=1)
    expected_result: str = Field(min_length=1)


class TestDatum(BaseModel):
    name: str
    value: str
    purpose: str


class TestCase(BaseModel):
    id: str = Field(description="Stable identifier such as TC-001")
    scenario_group: str = Field(
        default="General scenario",
        min_length=1,
        description=(
            "Business journey or capability shared by related cases, such as Account sign-in; "
            "not the individual test condition or expected outcome"
        ),
    )
    title: str = Field(
        description="Specific action, distinguishing condition and observable expected outcome"
    )
    objective: str = Field(
        description="What this individual case verifies and which requirement or risk it covers"
    )
    category: TestCategory
    priority: str = Field(description="One of P0, P1, P2, P3")
    execution_mode: ExecutionMode
    feasibility_reason: str = Field(
        min_length=1,
        description="Why this scenario is suitable for automation or requires manual testing",
    )
    preconditions: list[str] = Field(default_factory=list)
    steps: list[TestStep] = Field(min_length=1)
    test_data: list[TestDatum] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    acceptance_criteria_covered: list[str] = Field(default_factory=list)
    gherkin: str | None = Field(
        default=None,
        description="Given/When/Then scenario when the requested format is BDD",
    )

    @field_validator("gherkin")
    @classmethod
    def untagged_gherkin(cls, value: str | None) -> str | None:
        from app.services.workspace_policy import without_tags

        return without_tags(value) if value else value


class TestSuite(BaseModel):
    feature_name: str
    generation_source: GenerationSource = GenerationSource.COPILOT
    memory_key: str | None = None
    output_format: TestFormat = TestFormat.NORMAL
    assumptions: list[str] = Field(default_factory=list)
    coverage_notes: list[str] = Field(default_factory=list)
    test_cases: list[TestCase] = Field(min_length=1)


class GenerateRequest(BaseModel):
    interpret_prompt: bool = False
    requested_workflow: (
        Literal["website-framework", "test-cases", "stories", "business-analysis"] | None
    ) = None
    website_source_text: str | None = Field(default=None, max_length=24000)
    website_source_receipt: str | None = Field(default=None, max_length=200)
    finance_calculation: dict[str, object] | None = None
    finance_product_id: str | None = Field(default=None, max_length=50)
    finance_journey_ids: list[str] = Field(default_factory=list, max_length=20)
    description: str = Field(min_length=10, max_length=30_000)
    additional_context: str = Field(default="", max_length=100_000)
    output_format: TestFormat = TestFormat.NORMAL
    generation_target: GenerationTarget = GenerationTarget.AUTO
    manual_testing_type: ManualTestingType = ManualTestingType.API
    uploaded_brd_receipt: str | None = Field(default=None, max_length=200)
    uploaded_brd_text: str | None = Field(default=None, max_length=30000)
    llm_model: LlmModel = LlmModel.AUTO_FALLBACK
    business_rules: list[BusinessRule] = Field(default_factory=list, max_length=100)

    @field_validator("description")
    @classmethod
    def meaningful_description(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Description cannot be blank")
        return value.strip()


class ReviewFeedbackRequest(BaseModel):
    test_case_id: str | None = Field(default=None, min_length=1)
    request: GenerateRequest
    suite: TestSuite
    comments: str = Field(min_length=3, max_length=4000)

    @field_validator("comments")
    @classmethod
    def meaningful_comments(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 3:
            raise ValueError("Enter at least 3 characters of review comments")
        return value


class ExpandRequest(BaseModel):
    request: GenerateRequest
    existing_titles: list[str] = Field(default_factory=list, max_length=100)


class JiraPublishRequest(BaseModel):
    issue_key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*-\d+$")
    suite: TestSuite
    selected_case_ids: list[str] = Field(min_length=1)
    add_comment: bool = True


class JiraPublishResult(BaseModel):
    issue_key: str
    attachment_name: str
    attachment_url: str | None = None
    comment_added: bool


class JiraRequirement(BaseModel):
    issue_key: str
    summary: str
    description: str = ""
    acceptance_criteria: list[str] = Field(default_factory=list)
    source_fields: list[str] = Field(default_factory=list)

    @property
    def generation_description(self) -> str:
        sections = [f"Jira story {self.issue_key}: {self.summary}"]
        if self.description:
            sections.append(f"Description:\n{self.description}")
        if self.acceptance_criteria:
            criteria = "\n".join(
                f"AC-{index:03d}: {criterion}"
                for index, criterion in enumerate(self.acceptance_criteria, 1)
            )
            sections.append(f"Acceptance criteria:\n{criteria}")
        return "\n\n".join(sections)


class JiraGenerateRequest(BaseModel):
    issue_key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*-\d+$")
    output_format: TestFormat = TestFormat.NORMAL
    generation_target: GenerationTarget = GenerationTarget.AUTO
    manual_testing_type: ManualTestingType = ManualTestingType.API
    llm_model: LlmModel = LlmModel.AUTO_FALLBACK
    additional_context: str = Field(default="", max_length=10_000)


class DocumentSource(BaseModel):
    filename: str
    media_type: str
    extracted_characters: int = Field(ge=1)


class BusinessRuleDocumentResult(DocumentSource):
    business_rules: list[BusinessRule] = Field(min_length=1, max_length=100)


class SuiteRequest(BaseModel):
    suite: TestSuite


class AcceptSuiteRequest(SuiteRequest):
    validation: "ValidationReportPayload"
    selected_case_ids: list[str] = Field(min_length=1)
    manual_format: ManualArtifactFormat = ManualArtifactFormat.EXCEL
    accepted_by: str = Field(min_length=2, max_length=100)
    workflow_context: dict[str, object] | None = None


class ValidationReportPayload(BaseModel):
    passed: bool
    score: int = Field(ge=0, le=100)
    acceptance_criteria_total: int = Field(ge=0)
    acceptance_criteria_covered: int = Field(ge=0)
    findings: list[dict[str, object]] = Field(default_factory=list)


class AcceptedArtifact(BaseModel):
    filename: str
    format: str
    case_count: int = Field(ge=0)
    size_bytes: int = Field(ge=0)
    sha256: str


class AcceptanceReceipt(BaseModel):
    agent_profile: str | None = None
    selected_suite_sha256: str | None = None
    accepted_at: str
    accepted_by: str
    suite_hash: str
    selected_case_ids: list[str]
    output_directory: str
    artifacts: list[AcceptedArtifact]


class TestExecutionResult(BaseModel):
    case_id: str
    status: ExecutionStatus
    actual_result: str = Field(default="", max_length=5_000)
    duration_ms: int = Field(default=0, ge=0)


class ExecutionRequest(SuiteRequest):
    results: list[TestExecutionResult] = Field(min_length=1)


class ExecutionSummary(BaseModel):
    results: list[TestExecutionResult]
    total: int
    passed: int
    failed: int
    blocked: int
    not_run: int
    pass_rate: float


class AutomationRunRequest(BaseModel):
    """Request to run the repository's fixed C# automation project."""

    suite: TestSuite | None = None  # Accepted for compatibility; never selects executed tests.
    timeout_seconds: int | None = Field(default=None, ge=1, le=3600)


class AutomationRunReport(BaseModel):
    """Bounded, reviewable result from one controlled automation run."""

    status: str
    project: str
    suite_case_count: int
    execution_scope: str = "repository-checks"
    test_results: list[dict[str, str]] = Field(default_factory=list)
    error: str | None = None
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    skipped: int = Field(ge=0)
    duration_ms: int = Field(ge=0)
    output: str = Field(max_length=12_000)
    not_run: int = Field(default=0, ge=0)
    results_available: bool = True
    report_id: str | None = None
    report_error: str | None = None


class DefectDraft(BaseModel):
    id: str
    title: str
    severity: str
    test_case_id: str
    expected_result: str
    actual_result: str
    requirement_mappings: list[str]
    status: str = "draft-review-required"


class MetricsReport(BaseModel):
    total_tests: int
    manual_tests: int
    automated_tests: int
    manual_coverage: float
    automation_coverage: float
    executed: int
    passed: int
    failed: int
    blocked: int
    pass_rate: float
    total_defects: int
    defect_density: float
