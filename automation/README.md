# Quality Lifecycle Studio C# BDD automation

The repository BDD project lives in `frameworks/repository/`. Paths such as `Features/` and
`Input/` below are relative to that project directory.

`Features/JiraStories.feature` verifies story publication rejects missing approval,
unknown or duplicate selections, and blank reviewers before contacting Jira. It uses
the shared Workflow HttpClient service, request builder, bindings and Input/Workflow.Json.
Run it with `--filter FullyQualifiedName~JiraStoryApprovalBoundary` against a local test app.
These rejection scenarios never create Jira issues. Jira creation payloads and partial
failures are covered with mocked HTTP responses in `tests/integration/test_jira_stories.py`; actual
Jira creation requires a configured test project and has not been verified by these tests.

Native JMeter/SQL/Oracle script-pack API coverage is in `Features/ScriptPacks.feature`, with
its bindings, HttpClient service, request builder and `Input/ScriptPacks.Json` fixtures.
See [test script packs](../docs/test-script-packs.md) for generation and execution instructions.

This project contains live ReqnRoll scenarios for the UI, API, and security boundaries.
The scenarios intentionally run against a separately started application so CI can choose
the environment and credentials without embedding secrets in source control.

Start the app, then run the API and security scenarios:

```bash
QUALITY_LIFECYCLE_BASE_URL=http://127.0.0.1:8000 \
API_AUTH_TOKEN="$API_AUTH_TOKEN" \
dotnet test automation/frameworks/repository/QualityLifecycle.Automation.csproj --filter "TestCategory=api|TestCategory=security"
```

Install the Playwright browser once before UI runs:

```bash
pwsh automation/frameworks/repository/bin/Debug/net8.0/playwright.ps1 install chromium
dotnet test automation/frameworks/repository/QualityLifecycle.Automation.csproj --filter TestCategory=ui
```

`QUALITY_LIFECYCLE_BASE_URL` defaults to `http://127.0.0.1:8000`. Security scenarios require authenticated access to be configured. The development runner uses
`API_AUTH_TOKEN` when available; otherwise it authenticates the configured
`APP_USERNAME`/`APP_PASSWORD` and supplies a signed `API_SESSION_COOKIE` to the BDD process.
Request builders attach credentials only to authenticated requests. The negative security
scenario sends neither a bearer token nor a session cookie, and still requires HTTP 401.
Session cookies and passwords are redacted from runner output and API attachments.

The Python unit and integration suite remains under `tests/` and runs with `pytest`. The
ReqnRoll project here is the live UI/API/security automation suite and runs with `dotnet test`.

## Allure HTML reports from the workspace

The project includes the native [Allure Reqnroll adapter](https://allurereport.org/docs/reqnroll/).
Install Java and Allure **2** CLI with `--single-file` support on the application host, then run:

```bash
dotnet restore automation/frameworks/repository/QualityLifecycle.Automation.csproj
```

Open **Progress & execution → Run BDD tests**. The runner executes only this project and collects
TRX counts plus native Allure scenario/step results in a fresh temporary directory per run. It then
runs `allure generate --single-file` and persists the standalone HTML for downloading. No generated
suite or unit-test project is executed. Report generation errors are displayed separately from test
failures, so a missing Allure CLI never changes a pass/fail result.

`ALLURE_EXECUTABLE` defaults to `allure`; `ALLURE_TIMEOUT_SECONDS` defaults to 120. The runner sets
`ALLURE_CONFIG` for each execution, so concurrent result files and older results are never mixed.
The runtime needs .NET 8, restored packages, Playwright Chromium, Java, Allure 2, and write access to
the organizational-memory directory. The application Docker image bundles this toolchain and builds the project during deployment.
Render runs target the service's public HTTPS URL; `ALLOWED_HOSTS` must include `127.0.0.1`
and `localhost` as well as the public hostname. Existing Render services must apply the
updated environment values from `render.yaml` and redeploy the image. Local build
outputs are excluded from the Docker context to keep restored paths platform-correct.
The validation scenario supplies the configured session or token. The negative authentication scenario omits both.

Pass/fail/not-run counts represent test scenarios (outline example rows are separate tests).
Not run uses TRX `NotExecuted` outcomes, not skipped individual steps after a scenario failure.
Authentication prerequisites and assertions remain those defined by the existing repository tests.

## Framework folders

The project now uses `Reqnroll`, `Features`, `StepDefinitions`, `Hooks`, `TestContext`,
`Services`, `Builders`, `Models`, `Utilities`, `TestResults/Reports`, and `Input` as sibling
folders. `Reqnroll/Repository.runsettings` configures TRX output. The project lives at
`automation/frameworks/repository/QualityLifecycle.Automation.csproj`. The solution and CI reference this path.

`WorkspaceStepDefinition.cs` delegates transport/browser work to services and request
construction to the builder/model. `Hooks/Hooks.cs` disposes scenario resources.
`Input/TestData.Json` is copied to build output and read by the security scenario.

Run with:

```bash
dotnet test automation/frameworks/repository/QualityLifecycle.Automation.csproj --results-directory automation/frameworks/repository/TestResults/Reports
```

Live workspace Allure HTML reports now also go into
`automation/frameworks/repository/TestResults/Reports`; old report links still resolve to the earlier storage location.
Persist this directory on deployed hosts to retain new reports across redeployments.

## Approved quotation payload builder

C# API handling uses `System.Net.Http.HttpClient` in `Services/ApiService.cs`.
Generated C# packs also use an injected HttpClient with `IHttpClientFactory`/`AddHttpClient`,
asynchronous sends, and cancellation support. Generation validation rejects alternative
HTTP clients such as RestSharp, Flurl, legacy WebRequest, and Playwright API request contexts.

`Input/QuotationRequest.Json` contains the exact user-supplied Outlet/Finance/Vehicle/Parameters
payload. `Models/QuotationRequestModel.cs` preserves every JSON name, including `Outlet.code`
and `Vehicle.VehicleRegstrationDate`. `Builders/QuotationRequestbuilder.cs` exposes typed fluent
setters for those existing fields; decimal fields remain decimal and the date remains a string.

```csharp
var request = QuotationRequestBuilder
    .FromFile("Input/QuotationRequest.Json")
    .WithDeposit(5000m)
    .WithTerm(36)
    .Build();
```

`QuotationRequestService` accepts `ApprovedQuotationRequestStrategy` for the unchanged payload
or `ConfiguredQuotationRequestStrategy` with an action applying explicit typed builder overrides.
Each build is an independent immutable snapshot. Unknown JSON fields and missing required members
are rejected; the builder does not invent fields or validate unprovided business rules.
The application workspace's own `/api/generate` request model remains separate from this finance
endpoint payload.

Generated packs receive the same model, builder, strategies and Input file. For quotation features,
named request fixtures also go through the typed builder. The deterministic step
`Given the approved quotation request` loads the exact default payload. Configure the actual
method, endpoint and credentials separately; no finance endpoint or success result is inferred.

Across all generated languages, StepDefinitions must delegate to services/strategies, with no
if/else, switch/match/case, unless or ternary expressions. Static checks enforce this policy;
ordinary validation guards remain allowed inside services.

## Code-generation approval regressions

`Features/CodeGeneration.feature` checks failed and inconsistent Quality Gate reports and full-pack
creation with a current passing report despite historical suite notes. The scenarios use
`Input/CodeGeneration.Json`, the dedicated request builder and `CodeGenerationService` through the
shared HttpClient service. The input describes the existing workspace health endpoint; it does
not introduce a finance request contract. These checks do not call AI providers.

Run against a separately started application with:

```bash
dotnet test automation/frameworks/repository/QualityLifecycle.Automation.csproj --filter FullyQualifiedName~CodeGeneration
```

This verifies the code-generation API boundary. Execute the returned pack separately to verify
its discovered Gherkin scenarios against `API_BASE_URL`; repository API results are not generated
suite execution evidence.

## Production BDD checks

The web runner executes the prebuilt project with `--no-build --no-restore --filter TestCategory=production-smoke`.
This covers two UI, four API and three security scenarios. Its report carries the scope
`production-smoke`. The full suite includes account creation and profile edits and belongs
in an isolated test environment.

1. Enable browser login with `APP_PASSWORD` and `SESSION_SECRET`. Create a dedicated managed
   account with the Automation tester role and set `AUTOMATION_RUNNER_USERNAME` to its username.
2. Configure `QUALITY_LIFECYCLE_BASE_URL` with the public HTTPS origin. Add the exact host to
   `ALLOWED_HOSTS`. Keep the loopback hosts for container readiness.
3. Redeploy the image and select **Run BDD tests**. Check the discovered counts and the report.
   A pending build marker requires a clean deployment. The runner session expires within the
   configured execution timeout plus 30 seconds, capped at the normal session lifetime.
   Disabling the managed account revokes access.

Production keeps generated C# packs available for download. Review the bundle and use
[Generated suite execution](../.github/workflows/generated-suite.yml) with an isolated
test target and restricted environment secrets. The hosted app does not install or execute
these packs. Local development keeps its existing installation and rebuild workflow.
The container keeps application code and prebuilt tests read-only. Its writable directories
hold user data, output, shared agent rules and test reports.

## Microsoft User Secrets in local development

The project uses `UserSecretsId=quality-lifecycle-studio-local`. Set
`USER_SECRETS_ENABLED=true` and `ENVIRONMENT=development` to load credentials from
Microsoft's local `secrets.json` during direct `dotnet test` runs. The Python app can
read the same store. See [local User Secrets setup](../docs/local-user-secrets.md) for
commands, file locations, and precedence. Production uses environment variables.

## Test case titles and IDs

Scenario titles use `TC-<AREA>-<NNN> - <expected behavior>` in plain language.
Areas are UI, API, CODE, SEC, FLOW, JIRA, and SCRIPT. Preserve IDs when rewording
a title and allocate a new number for new coverage. Each outline example has
its own `caseId`, included in the title. Steps, fixtures and assertions are unchanged.
`Input/CaseTitles.Json` lists all 28 IDs and readable titles for the workspace's
execution results. Keep this catalog in sync when adding or renaming repository
scenarios. The workspace resolves runner method names to these titles; unknown
test IDs retain their original runner names. Raw TRX files retain NUnit names.

## Guest confidentiality checks

`Features/GuestAccess.feature` uses `HttpClient` and `Input/GuestAccess.Json` to verify the
static guest preview and denial of GET/HEAD access to execution evidence and workspace data.
Run on an isolated target with a future `TEMPORARY_GUEST_ACCESS_UNTIL`, `APP_PASSWORD` and
`SESSION_SECRET` configured. Never enable guest access on production merely to run these checks.
For local HTTP use a development target; production Secure cookies require HTTPS. The report ID
is a synthetic lookup value: access must be rejected by middleware before report lookup.
Run the full configured pack normally; for the affected security/API regression subset:

```sh
dotnet test automation/frameworks/repository/QualityLifecycle.Automation.csproj --filter 'FullyQualifiedName~GuestPreviewConfidentiality|FullyQualifiedName~QualityLifecycleStudioSecurityControls|FullyQualifiedName~QualityLifecycleStudioAPI'
```

These tests do not call AI providers and do not validate generated quotation suites.

## Auto-finance reference calculation APIs

`Features/AutoFinance.feature` adds 12 live cases for the configured domain catalogue,
zero/positive nominal interest, balloons, last-payment rounding, amount financed, supplied VAT,
observed-value mismatches and invalid requests. Its typed HttpClientFactory service, request
builder, model, bindings and `Input/FinanceCalculations.Json` use the shared structure.
The input vectors are synthetic arithmetic cases, not quotations or approved pricing policy.
The default project discovers them with the existing features; targeted runs may use
`--filter FullyQualifiedName~AutoFinance`. See [domain tools](../docs/auto-finance-domain.md).

`BaReview.feature` executes three BA Agent input-rejection scenarios against the configured server: missing description, short text and a forged uploaded-document receipt. Fixtures, request builder, HttpClient service and bindings are included. These scenarios validate the input/evidence boundary; substantive LLM-generated review content is checked with isolated unit/browser fixtures and requires configured provider access for a live review.

Role authorization checks are in `Features/RoleAccess.feature`, with role fixtures in
`Input/RoleAccess.Json` and synthetic account data in `Input/RoleAccount.Json`. Run them against
an isolated configured server/database with `QUALITY_LIFECYCLE_BASE_URL`, `ROLE_TEST_ADMIN_USER`
and `ROLE_TEST_ADMIN_PASSWORD`. The pack creates temporary accounts, checks permitted/denied
operations and role-change session revocation, and deletes its accounts after each scenario:

```sh
dotnet test QualityLifecycle.Automation.csproj --filter FullyQualifiedName~RoleSpecificWorkspaceAuthorization
```

Permitted generation probes deliberately use an invalid BRD and expect schema validation rather
than invoking an AI provider. These checks verify authorization, not generated-suite execution.

## Knowledge agent lifecycle

`Features/KnowledgeAgents.feature` covers drafts, review-before-publish, publication,
draft isolation, rollback, withdrawal, stale edits, source-review acknowledgement,
authentication, validated JSON import and rejection of model overrides. It uses the shared framework folders:
`StepDefinitions/KnowledgeAgentStepDefinition.cs`, `Services/KnowledgeAgentService.cs`,
`Builders/KnowledgeAgentRequestBuilder.cs`, `Models/KnowledgeAgentModel.cs`,
`TestContext/KnowledgeAgentScenarioContext.cs` and `Input/KnowledgeAgents.Json`.
Transport uses the shared `ApiService` and `System.Net.Http.HttpClient`; bindings contain
no conditional branches. Existing repository scenarios are preserved.

Run against a dedicated configured test application with API authentication enabled:

```bash
QUALITY_LIFECYCLE_BASE_URL=http://127.0.0.1:8001 \
API_AUTH_TOKEN="$API_AUTH_TOKEN" \
dotnet test automation/frameworks/repository/QualityLifecycle.Automation.csproj \
  --filter FullyQualifiedName~KnowledgeAgentLifecycle \
  --logger "trx;LogFileName=knowledge-agents.trx" \
  --results-directory automation/frameworks/repository/TestResults/Reports/knowledge-agents
```

The scenarios create fixture knowledge definitions, then withdraw and delete only their
own records in scenario cleanup. They require an administrator service token or browser
session; the anonymous scenario intentionally omits both and requires HTTP 401. The model
field rejection sends an intentionally unsupported definition field; no provider is called.
These tests do not alter quotation payloads or validate an unrelated generated test pack.

The current implementation was executed against an isolated full FastAPI test application:
43 discovered/executed scenarios, 43 passed, 0 failed or skipped, verified from TRX counters:
13 knowledge lifecycle/import, 8 domain profile, 16 existing script pack and 6 workspace
presentation contracts.
The local report is `TestResults/Reports/knowledge-agents/knowledge-agents.trx`.

`Features/DomainProfiles.feature` covers creating and activating custom profiles,
protected built-ins, baseline/model validation, stale updates and anonymous access.
Its matching DomainProfile bindings, HttpClient service, request builder, model,
scenario context and `Input/DomainProfiles.Json` are included. Cleanup restores the
original selection and deletes only profiles created by the scenario.

`Features/WorkspacePresentation.feature` covers five updated page contracts and
the core agent catalogue. Matching WorkspacePresentation bindings, service, builder,
model and `Input/WorkspacePresentation.Json` preserve executable API coverage for
the updated Python assertions.

Run all affected contracts against a dedicated configured application:

```bash
dotnet test automation/frameworks/repository/QualityLifecycle.Automation.csproj \
  --filter 'FullyQualifiedName~KnowledgeAgentLifecycle|FullyQualifiedName~DomainProfileConfiguration|FullyQualifiedName~PerformanceAndDatabaseScriptPacks|FullyQualifiedName~WorkspacePresentationContracts' \
  --logger "trx;LogFileName=knowledge-agents.trx" \
  --results-directory automation/frameworks/repository/TestResults/Reports/knowledge-agents
```

Set `QUALITY_LIFECYCLE_BASE_URL` and `API_AUTH_TOKEN` as above. These runs exercise
the repository API application; they do not establish results for separately generated
customer packs or external AI providers.

## Direct website framework routing

`Features/WebsiteFramework.feature` exercises `/api/agent/run` with the supplied CareerPilot
prompt and verifies the ZIP, Selenium dependencies, page object, bindings, smoke feature and
explicit not-run status. Four rejection cases cover loopback, credentials, multiple URLs
and unsupported stacks. Input/WebsiteFramework.Json contains the approved prompts; the
request builder and service use HttpClient. Existing website-inspection scenarios remain.

Run against a separately configured local app:

```sh
QUALITY_LIFECYCLE_BASE_URL=http://127.0.0.1:8001 dotnet test automation/frameworks/repository/QualityLifecycle.Automation.csproj --filter 'FullyQualifiedName~DirectWebsiteFrameworkRequests|FullyQualifiedName~PublicWebsiteInspectionForUITestDesign' --results-directory automation/frameworks/repository/TestResults/Reports
```

This verifies the application API. Generated Selenium packs must also be executed separately
in their target environment; repository results do not establish that they pass.

## Prompt interpretation

`Features/PromptIntent.feature` exercises the real structured AI intent endpoint using
the explicit Codex route pinned to gpt-6-astra. It checks a paraphrased framework request,
direct test cases and clarification for a bare requirement. Requests are in
Input/PromptIntent.Json with executable bindings, a request builder and HttpClient service.
These scenarios require the configured mandatory model to be accessible to the server.
Run with `--filter FullyQualifiedName~UnderstandTheRequestedTaskOutcome`. Mocked Python
checks verify dispatch and provider propagation separately; they do not establish live
model availability or live classification results.

Generated website packs now expose named Pages/\*Page.cs classes, shared components,
category feature folders, native appearance-selection cases and NUnit category metadata.
The live framework API scenario asserts those files and the returned suite/page manifest.
Generated browser tests run in their own project and target environment; their TRX reports
are independent from this repository API project's results.
