# Architecture

## Repository layout

```text
app/
  api/             FastAPI routes and request dependencies
  core/            Identity, settings, provider policy and observability
  agents/          Agent implementations and provider adapters
  orchestration/   Agent runtime and generation pipelines
  services/        Workspace and domain operations
  schemas/         Pydantic request, response and workflow contracts
  repositories/    Persistence and local credential storage
  integrations/    Jira integration
  utils/           Focused shared utilities
  static/          Browser UI assets
  documentation/   Guides served by the application
automation/
  generators/      Pack generators, layout and contract validation
  templates/       Source templates and approved data for generated packs
  frameworks/
    repository/    Executable C# ReqnRoll suite that tests AutoFinanceQuality
mobile/
  android/         Android project
  ios/             iOS project
  scripts/         Build, sync and preview commands
  src/             Mobile shell and transport
  tests/           Node and Playwright checks
tests/
  unit/            Isolated component tests
  integration/     App services, stores, and runner integration tests
  contract/        API, model policy and generated automation contracts
  e2e/             Browser regressions
  fixtures/        Browser backend, C# and Node harnesses
workspace/         Runtime options, standards, domain baselines and reference reports
docs/              Architecture, audit, testing and operations guides
tools/             Developer and CI utilities
.github/workflows/ Build, quality and reviewed execution jobs
```

The application still starts at `app.main:app`. The repository BDD project's directory is
`automation/frameworks/repository/`. Existing local configuration that uses the old default
project path resolves to the new one. Download links also resolve reports in the previous checkout
location. Generated packs retain their established internal layout and run independently.

## Runtime policy

The provider boundary combines repository-owned instructions with typed runtime contracts.
Copilot uses `claude-haiku-4.5` and Codex CLI uses `gpt-6-astra` in all stages and retries.
OpenAI API and Gemini have separate settings. Only the explicit `auto-fallback` route may
switch providers. The Copilot registry still restricts adapters to its approved runtime ID.
See the [model policy](../.github/agents/model-policy.md) for routing details.

## Functional agents

The solution uses a hybrid agent architecture. Repository-owned `.github/agents/*.agent.md` files
are the readable behavior and responsibility layer. `app/agents/agent_instructions.py` loads only an
allowlisted set of those files into Copilot sessions. Python remains the governed execution layer,
so Markdown instructions cannot bypass typed schemas, quality gates, storage rules, or security
boundaries.

All Copilot-backed agents use `app/agents/runner.py`. This shared runtime owns authentication,
restricted session configuration, event handling, timeouts, JSON extraction, and Pydantic output
validation. A small `StructuredAgentDefinition` declares each agent's output model and safe error
messages. Agent-specific Python therefore supplies only typed contracts and request envelopes;
behavior, domain rules, and generation policy stay in the corresponding Markdown files.

Team or project requirements are layered from `.github/agent-profiles/<AGENT_PROFILE>/profile.md`.
Optional per-agent Markdown in the same directory adds domain-specific terminology, test risks,
framework conventions, and output rules. Profile names are path-safe, the profile must exist, and
base policies are always loaded first. An optional profile `knowledge/` directory supplies
version-controlled domain baselines to the same Copilot session. The active Auto Finance profile
uses a normalized Quotation Service BRD v1.0 baseline; it is grounding context rather than model
fine-tuning.

The application is coordinated as fifteen explicit roles under `app/agents/`. QA Master consumes
the normalized UI text or uploaded BRD, analyzes the requirement, and designs risk-based scenario
intent. ReqForge transforms that intent according to the requested `output_format` and routes an
explicit `generation_target`, or the target inferred from terms such as Playwright, automation,
manual test, exploratory, and usability. Ambiguous or neutral requests fan out to both specialists.

1. `InputAgent` normalizes pasted text or extracts requirements from supported documents.
2. `BusinessRulesAgent` grounds generation in explicit `BR-*` constraints and traceability.
3. `KnowledgeAgent` checks for an exact validated match before any Copilot request.
4. `AgentRuntime` starts the Markdown-directed QA Master coordinator with governed lookup, design,
   validation, storage, and completion tools; `QAMasterAgent` then defines specialist routing.
5. `ReqForgeTransformerAgent` converts those scenarios to the requested manual or BDD test-case
   representation and selects the applicable specialists.
6. `ManualTestCaseGeneratorAgent` creates human-led test cases with structured observable steps.
7. `AutomationTestCaseGeneratorAgent` receives the automation route segregated by ReqForge and
   creates only repeatable deterministic UI, API, integration, or BDD automation scenarios. Its
   generation request always asks for executable Gherkin so scenarios can be packaged as a
   framework-compatible `.feature` file; parameterized outlines retain complete Examples tables.
8. `TestDataAgent` fills missing case-aligned values with privacy-safe synthetic data.
9. `TestCaseValidatorAgent` independently checks coverage, traceability, duplicates, clarity,
   expected results, business-rule alignment, and specialist execution mode. Manual output is
   gated immediately after generation; both manual and automation output receive one
   findings-driven revision and cannot proceed if the revised suite still fails.
10. `ContextConverterAgent` accepts only a passing validation report and produces Xray-oriented
    CSV, Excel, JSON, or Gherkin `.feature` interchange files.
11. `OutputAgent` stores converted artifacts and exposes relevant approved examples as a bounded
    organizational knowledge source. This is retrieval-augmented generation, not model training;
    current business requirements always take precedence over retrieved examples. Feature files
    are retained as artifacts, while each Scenario or Scenario Outline is also stored as an
    individually indexed record with its mode, Gherkin, and requirement mappings.
12. `TestStorageAgent` retrieves and stores validated suites in repository-local SQLite memory.
13. `ExecutionAgent` validates results supplied by an approved manual or automation run.
14. `BugReporterAgent` creates review-required defect drafts for failed tests.
15. `MetricsAgent` calculates coverage, execution, and defect measures from reviewed evidence.

`MultiAgentTestPipeline` owns their execution order. A newly generated suite is stored only
when validation has no error findings. Retrieved suites are validated again before return.
Agent metadata is discoverable through `GET /api/agents`.
Execution remains controlled: the application does not run arbitrary commands, and defect drafts
are not published automatically.

```mermaid
flowchart LR
    Web[Browser workspace] --> API[FastAPI routes and auth middleware]
    Mobile[Capacitor Android and iOS] --> API
    API --> Intake[Document and public HTML intake]
    API --> Flow[Requirements and test design workflow]
    Intake --> Flow
    Flow --> Memory[(Validated memory and lifecycle stores)]
    Flow --> Agents[Agent orchestration and provider adapters]
    Policy[Versioned instructions, skills and guardrails] --> Agents
    Agents --> Providers[Copilot, Codex CLI, OpenAI API and Gemini]
    Providers --> Quality[Typed output and independent quality gates]
    Memory --> Quality
    Quality --> Pack[Automation templates and artifact generators]
    Pack --> Review[Human review and export]
    API -->|Explicit approved publication| Jira[Jira]
    API --> Runner[Configured repository ReqnRoll runner]
    Runner --> Evidence[TRX and Allure evidence]
    Review -->|Reviewed cycle bundle| CI[External execution workflow]
    CI --> Evidence
```

## Boundaries

- `app/main.py`: application composition, middleware, static pages and remaining HTTP routes.
- `app/api/automation_routes.py`: shared HTTP execution coordination, overlap control and evidence
  recording. The execution agent manages the local test process.
- `app/services/`: application use cases and orchestration.
- `app/agents/__init__.py`: stable agent contracts, discoverable metadata, and organization
  runtime allowlist policy.
- `app/orchestration/pipeline.py`: generation use cases and the multi-agent pipeline.
- `app/services/document_ingestion.py`: bounded document extraction and input-agent normalization.
- `app/core/observability.py`: safe logging, request correlation, HTTP protections, and cancellation.
- `app/agents/test_case_generator_agent.py`: QA Master orchestration, ReqForge transformation,
  and specialist generation.
- `app/agents/runner.py`: the single GitHub Copilot SDK session and structured-output runtime.
- `app/orchestration/generator.py`: test-suite request envelopes, normalization, and declarative agent contract.
- `app/agents/reqnroll_step_definition_agent.py`: ReqnRoll schemas and a thin shared-runtime adapter.
- `app/agents/artifact_runner.py`: code-artifact provider fallback. A caller-supplied implementation
  validator runs after schema validation and local helper assembly. Incomplete output receives one
  repair attempt on its provider, then advances to the next configured provider only in the explicit fallback route. Transport
  failures also advance only in that route. Only validated artifacts reach previews/downloads; request-specific findings
  stay in repair prompts and user-facing errors, not application logs. Domain runtime configuration
  is documented separately from code completeness and must be validated by generated code.
- `app/repositories/memory.py`: normalized fingerprinting and repository-local SQLite suite retrieval.
- `app/schemas/models.py`: validated domain and API data contracts.
- `app/integrations/jira.py` and `app/services/exporter.py`: outbound integrations.
- `app/api/dependencies.py`: composition root.

The Copilot session disables its opaque model memory, tools, MCP servers, skills, repository
instruction discovery, file hooks, host Git operations, and session storage. The application
instead owns an auditable exact-match SQLite memory. Jira publication remains a separate,
explicit user operation.

## Request flow

1. FastAPI validates the request with Pydantic.
2. `TestGenerationService` fingerprints the requirement, context, format, and generation target.
3. A known exact match returns immediately from organizational memory without calling Copilot.
4. Otherwise, the selected route invokes its provider adapter with trusted policy and bounded input.
5. The coordinator or local pipeline derives scenario intent from the normalized UI or BRD request; ReqForge calls the
   selected specialist, or both specialists sequentially, and combines their structured suites in
   the requested manual or BDD format.
6. The quality gate validates automation/manual feasibility, deduplicates, caps, and formats the
   result.
7. The suite is stored in organizational memory and rendered as manual test steps or ReqnRoll-compatible Gherkin.

### Shared workspace policies and multi-language artifacts

`.github/agents/business-rules.agent.md` is the canonical persistent rule store. The rules editor writes
atomically to its marked Markdown bullet section, preserving surrounding instructions; the business-rules enrichment boundary loads it before generation and knowledge
lookup. Legacy request-specific rules are still accepted but cannot overwrite a conflicting shared ID.
`workspace/feature-standards.md` and `workspace/automation-standards.md` are reread rather than cached.
Feature standards and agent/profile Markdown enter generation cache identity without changing review identity. Generated
Gherkin strips tag lines at the model and feature-export boundaries while preserving doc strings.

`MultiLanguageAgent` routes C# through the existing ReqnRoll agent and provides Java, Python,
JavaScript, TypeScript and Ruby declaration adapters. Full implementations use `ArtifactGenerationRunner`
with language, coverage, source path, placeholder and configuration checks. These checks are static;
compilation and live execution remain separate. The language selector is included in browser cache
identity, along with the current standards. Artifacts from another language cannot satisfy a request.

`DashboardStore` records bounded completed activity in a separate SQLite database beside organizational
memory. The BDD history view filters repository-check operations and retains the latest 200 BDD
runs independently of generation activity. Live progress is process-local. The fixed Reqnroll
project emits TRX counts and native Allure results in isolated temporary directories. Allure 2
generates a standalone HTML report from redacted result JSON; raw attachments are excluded.
Reports persist beside the database with authenticated downloads and a 200-report retention limit.
Generated suites do not gate or select repository execution. A process-local lock prevents
overlapping runs from rebuilding the same project concurrently.

The wheel packages `app`, `automation.generators` and the frontend and framework assets they
load. Docker also copies the workspace policies and executable repository BDD project. The clean
wheel check confirms those two directories stay outside the Python distribution.

## Automation artifact layout

`automation/generators/automation_layout.py` defines a shared path policy for every language. Generation,
download and reviewed CI export apply it before returning artifacts. Root dependency manifests
remain native to the selected language; Reqnroll contains discovery/runner configuration.
C# deterministic helpers are split into context, service, builder, model and utility templates.
`automation/generators/automation_pack.py` refreshes approved features and input data for each full pack, including
when implementation source is reused from memory. Python uses a temporary Behave discovery tree
so the authored framework layout remains consistent. The in-app runner executes the configured operator-installed project. Exported lifecycle bundles
can also run in the reviewed external CI workflow. Both builds and test processes execute code
with the runner identity, so treat project installation and CI review as privileged operations.

New standalone repository reports are stored in TestResults/Reports beside the configured
.csproj; legacy report lookup remains available next to the organizational-memory database.
Both database storage and the new report directory require persistence for deployment retention.

The user-supplied quotation payload in `automation/templates/framework/QuotationRequest.Json` is the
current request-shape authority. Generation instructions embed it after older profile guidance;
C# baseline artifacts supply a fixed typed model, fluent builder and injectable request strategies.
Provider output cannot replace these supplied C# contract sources, and reused source must match
the current contract. Explicit value overrides use the builder; metadata and response oracles stay
outside the body. The same JSON is included in every pack's Input folder. Static step-definition
checks reject conditional dispatch across languages, including cached C# implementations.

### Auto Finance risk and execution evidence

The Auto Finance profile includes `knowledge/quotation-risk-and-evidence.md`, an engineering
playbook for equity/settlement, payment schedules, contributions/fees, APR, vehicle/residual,
mileage, maintenance, tax, effective configuration and access/resilience risks. It distinguishes
risk prompts from approved business requirements and links external terminology sources.
The existing profile loader supplies it to manual/automation generation and framework generation;
policy fingerprinting invalidates previously generated suite reuse when it changes. Other
profiles do not load this knowledge. Financial expected values still require approved independent
oracles and runtime fixtures; this knowledge does not implement a reference finance calculator.

Execution summaries reject duplicate suite/result IDs, unknown IDs, omitted cases and failures
without an observable actual result. Callers must explicitly submit blocked/not-run results.
The summary pass rate retains its suite-wide denominator (passed / all submitted cases), while
metrics count only passed + failed as executed. These checks validate submitted evidence integrity,
not the authenticity of a runner or correctness of financial calculations. Generated-pack BDD
execution in the target environment remains necessary.

## Repository evolution

Keep policy, templates, source and generated artifacts in their existing ownership boundaries.
New transport endpoints belong with the relevant router and reusable orchestration belongs in
services or the agent pipeline. Track diagnostic reports in the controlled evidence store and
keep transient output outside the source package. The [audit](architecture-audit.md) identifies
cross-boundary risks and the [plan](refactoring-plan.md) records work that needs separate approval.
