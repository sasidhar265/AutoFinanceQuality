# AutoFinanceQuality architecture audit

This document records the original audit batch. See the [repository layout](architecture.md#repository-layout) for current paths.

## Executive summary

The repository implements a modular FastAPI monolith with a static workspace, a Capacitor mobile
shell and multiple automation generators. Typed provider outputs, independent quality gates,
explicit approval and deterministic quotation assets are useful foundations. Release confidence is
limited by missing runtime policy files in the image, inconsistent local testing configuration and
unverified deployment and generated-code isolation. Retain the monolith and repair these boundaries
before expanding deployment.

## Baseline structure and stack

| Location                                   | Responsibility                                                                                |
| ------------------------------------------ | --------------------------------------------------------------------------------------------- |
| `app/`, `app/static/`                      | FastAPI entry point, authentication, Pydantic contracts, plain browser HTML/CSS/JS            |
| `app/services/`, `app/agents/`             | Document and website intake, lifecycle orchestration, provider adapters and quality gates     |
| `app/templates/`, `workspace/`, `.github/` | Framework sources, business inputs, automation standards, runtime instructions and CI         |
| `automation/`, `tests/`                    | .NET 8 ReqnRoll/NUnit with HttpClient and Playwright, Python pytest and generated-code checks |
| `mobile/`                                  | Node 22+ build, esbuild, Capacitor 8, Gradle Android and Swift/Xcode iOS                      |
| `tools/`, `docs/`, `test-artifacts/`       | Report builders, execution integration, operating guides and reference evidence               |

Runtime entry is `uvicorn app.main:app`. `app/dependencies.py` wires generation, `app/services/__init__.py`
coordinates the workflow, and `app/model_policy.py` enforces the pinned Copilot and Codex models.
Agent runners perform structured output validation and bounded repairs. Generation can use memory,
then routes through requirement review, story/scenario design, quality gates and packaging. The
application uses SQLite stores for accounts, knowledge, execution and memory. Jira publication is
an external, explicit operation. Docker uses Python 3.12 and .NET 8 and Render probes `/api/ready`.
The audit host used Python 3.13.6, .NET SDK 10.0.100 with 8.0.408 also installed, and Node 26.8.1.
The generated Selenium project targets .NET 10. The Android project targets SDK 36 with a minimum
of 24. The checked-in iOS app targets iOS 15 and its Swift package declares tools version 5.9.

The tracked TRX, performance verification ZIPs/reports, screenshots and workbook are evidence or
reference artifacts. Ignored `output/`, `.agent-memory/`, `application/` remnants, and build and test
caches were present. Retain them pending owner verification of provenance and retention.
The starting worktree was clean at commit `3002149` on `main`.

## Findings and priorities

Complexity is S for a local change, M for a cross-boundary change, and L for a rollout or migration.

| ID  | Severity | Evidence and impact                                                                                                                                                                                                                                                                                                                                                           | Resolution                                                                                                                                                                              | Size |
| --- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---- |
| A1  | High     | `Dockerfile` omits `.github/skills` and `.github/guardrails`, which `app/agent_instructions.py` reads unconditionally. Image readiness can succeed while agent calls fail.                                                                                                                                                                                                    | Copy policy and exercise policy loading at build time.                                                                                                                                  | S    |
| A2  | High     | `tools/run_stlc_bundle.py` builds and runs reviewed source with the workflow job identity. `.github/workflows/generated-suite.yml` provides target secrets to the tool from the start. A bundle manifest detects drift and provides no signing or runtime isolation.                                                                                                          | Use a separately approved runner identity, enforce network and filesystem isolation and verify review provenance. Protect the GitHub environment and minimize checkout permissions now. | L    |
| A3  | High     | `app/services/website_inspection.py` validates DNS and pins connections, but the body budget was applied after HTTP content decoding. A valueless HTML input type also raised an exception.                                                                                                                                                                                   | Bound streaming to identity responses and tolerate malformed optional fields. Enforce deployment network egress separately.                                                             | S/M  |
| A4  | High     | `app/config.py`, `app/role_access.py`, `app/services/stlc.py` and `render.yaml` operate around shared workspace state, a privileged service token and local storage. Tenant isolation, ingress topology, backup/restore and horizontally coordinated limits are unverified.                                                                                                   | Treat the current deployment as one trusted workspace. Verify controls before broad access or replica expansion.                                                                        | L    |
| A5  | Medium   | `pyproject.toml` omits the committed static PDF and SVG from wheels. Source installs hide the missing URLs.                                                                                                                                                                                                                                                                   | Package the assets and assert them in the clean-context wheel test. Document that operation also requires repository policies.                                                          | S    |
| A6  | Medium   | Four Python auth tests relied on developer settings, and mypy flagged optional HTML input and untyped generated actions. `make format-check` stopped on two existing files.                                                                                                                                                                                                   | Isolate dotenv resolution and make auth intent explicit. Correct typing and format the affected files only.                                                                             | S    |
| A7  | Medium   | `app/main.py` is 1,263 lines and `app/workflow_routes.py` imports its execution helpers at call time. Execution ownership and documentation disagree.                                                                                                                                                                                                                         | Move shared execution coordination alongside the transport routes. Keep route paths and OpenAPI stable.                                                                                 | M    |
| A8  | Medium   | `automation/` has ReqnRoll evidence and `tests/test_automation_layout.py` exercises a generated API pack, but the repository suite, generated Selenium suites, browser matrix, JMeter/SQL targets and native platforms have differing prerequisites.                                                                                                                          | Keep evidence per pack and make safe fixtures repeatable. Verify target contracts before execution.                                                                                     | M    |
| A9  | Medium   | `ci.yml`, `Dockerfile` and `pyproject.toml` provide quality, audit and smoke gates but lack locked production Python dependencies and immutable image/action references. The default job does not run mobile.                                                                                                                                                                 | Restore reproducible inputs, add independent mobile gates and verify advisory results before upgrading.                                                                                 | M    |
| A10 | Medium   | `app/services/document_ingestion.py` bounds files and ZIP expansion. Parsed PDFs and OCR still run inside the application trust domain.                                                                                                                                                                                                                                       | Require ingress quarantine and assess isolated parsing for untrusted intake.                                                                                                            | L    |
| A11 | Medium   | `docs/architecture.md`, `CONTRIBUTING.md` and `SECURITY.md` describe a Copilot-only or internal-proxy-only architecture that diverges from active routes and deployment configuration.                                                                                                                                                                                        | Reconcile operational policy, provider routing and evidence boundaries.                                                                                                                 | S    |
| A12 | Low      | `TestResults/`, `workspace/performance-verification/` and local build directories mix distinct lifetimes.                                                                                                                                                                                                                                                                     | Exclude local material from Docker context and document retention ownership.                                                                                                            | S    |
| A13 | High     | The installed Pillow 12.3.0 has 42 reported advisories with a fix in 13.0.0. `app/services/document_ingestion.py` and `app/appearance.py` parse user-supplied image bytes.                                                                                                                                                                                                    | Restrict decoder selection now and seek approval for a major dependency upgrade and parser regression tests.                                                                            | M    |
| A14 | Medium   | The original `tests/test_mobile_navigation_browser.py` expects `#theme-gear` and a Knowledge submenu, while the workspace uses a floating theme toggle and direct Knowledge link. An archived baseline sample times out before asserting navigation. Thirteen additional browser failures reproduced on the baseline, including stale journey and data-contract expectations. | Repair the old browser contracts against the current documented journey, then rerun the responsive matrix.                                                                              | M    |

### Additional boundary checks

- `app/observability.py`, `app/auth.py` and `app/role_access.py` implement request and identity
  boundaries. Role and guest ReqnRoll cases cover denied access. Runtime request budgets are process-local. The browser preview proxies the API same-origin,
  and the Capacitor shell uses its native HTTP transport. Proxy topology, production CORS policy
  and distributed enforcement remain unverified.
- `app/domain_profiles.py` and `app/services/stlc.py` bind caller-provided SQLite values and use
  transactions for conflicting writes. `app/protected_memory.py` applies retention to encrypted
  memory. Apply separate retention and authorization policies to lifecycle and account data.
- `app/static/scripts/knowledge-markdown.js` builds DOM nodes from reference Markdown.
  `app/automation_layout.py` validates pack paths, and the reviewed CI runner checks that paths and
  digests match its bundle manifest. These controls cover their named boundaries. A broader browser
  content and file-handling review still needs penetration-test evidence.
- `app/agents/runner.py` and `app/agents/artifact_runner.py` enforce structured provider output,
  timeout and repair limits. `app/services/usage.py` records available token and pricing evidence.
  Live provider policy enforcement, external data retention and billed usage remain unverified.
- A post-change AST graph of 88 Python modules and 349 direct module-scope import edges found no
  cycles in that scope. The identified runtime back-reference from workflow execution to
  `app/main.py` was removed. Dynamic imports elsewhere remain outside this graph.

The website review used the OWASP guidance on application and network controls. Structured outputs
and explicit authorization remain separate from prompt instructions. [SSRF prevention](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html) ·
[LLM prompt injection prevention](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html) ·
[GitHub Actions secure use](https://docs.github.com/en/actions/reference/security/secure-use).

## Baseline validation

| Check                         | Actual result                                                                                                                                                                                                                                                                                                             |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Python pytest                 | 840 passed, 4 failed, 182 skipped. Failures were login page output, browser redirect, tampered session and login cookies.                                                                                                                                                                                                 |
| Ruff and mypy                 | Lint passed. Mypy reported two errors. Python formatting reported two files and stopped the combined format command.                                                                                                                                                                                                      |
| Python dependency and package | `pip check` and wheel build passed. The local environment lacked `pip-audit` and `pytest-cov`.                                                                                                                                                                                                                            |
| .NET                          | Solution build passed with zero warnings. Restricted VSTest discovery could not bind a socket. An approved loopback run executed 99 repository scenarios with 95 passed and 4 failed. Three required unavailable provider responses. One domain-profile failure came from the audit fixture bypassing effective settings. |
| Mobile                        | Five Node tests passed. Initial build lacked installed esbuild. `npm ci` then installed the lockfile dependencies.                                                                                                                                                                                                        |
| External/runtime              | Docker was absent. Live providers, production, external Jira and transaction systems were excluded.                                                                                                                                                                                                                       |

## Target structure and migration

Keep `app/` as the runtime package. Place transport changes with existing route modules, shared
workflow coordination in `app/services/`, individual agent behavior in `app/agents/`, and framework
sources in `app/templates/`. Keep repository checks in `automation/` and `tests/`, platform builds
in `mobile/`, and retain policies under `.github/` and `workspace/`. Store newly generated packs and
run evidence in configured runtime or CI storage. This retains existing imports, deployment and
local developer entry points. See [the migration plan](refactoring-plan.md) for order and dependencies.

## Baseline maturity

Each score adds five criteria worth up to 20 points each. In order these are **design, implemented
controls, automated evidence, delivery/operations, and documented ownership**. A zero indicates no
evidence for the criterion. Five reflects limited evidence, ten partial coverage, fifteen verified
coverage of ordinary paths, and twenty requires repeatable evidence across the relevant boundary.
Intermediate values reflect the specific gaps in the findings. Scores are audit judgments.

| Dimension             | Five component scores | Total | Limiting evidence               |
| --------------------- | --------------------- | ----: | ------------------------------- |
| Repository structure  | 16/15/12/10/11        |    64 | A5, A12                         |
| Software architecture | 15/13/13/9/10         |    60 | A4, A7                          |
| AI agent architecture | 16/15/15/7/10         |    63 | A1, A11, live routes unverified |
| Automation framework  | 16/15/12/8/13         |    64 | A8, A2                          |
| Code quality          | 14/13/13/9/10         |    59 | A6, A7                          |
| Testing maturity      | 15/14/12/8/11         |    60 | A6, A8                          |
| Security              | 14/13/12/5/8          |    52 | A2–A4, A10, A11                 |
| CI/CD                 | 14/13/10/7/9          |    53 | A1, A9                          |
| Documentation         | 13/12/8/9/10          |    52 | A11                             |
| Maintainability       | 14/13/12/8/10         |    57 | A6, A7, A12                     |
| Scalability           | 9/8/6/5/7             |    35 | A4, capacity unverified         |
| Production readiness  | 13/12/10/5/8          |    48 | A1–A4, A8–A10                   |

## Prioritized technical debt backlog

1. Address the Pillow advisories and bound generated-code execution in an approved environment
   (A2, A10, A13).
2. Verify ingress, egress, workspace identity, persistence, retention and restore before expanding
   access (A3, A4).
3. Restore the full formatting gate and align the opt-in browser contracts with the documented
   workspace. Keep the passing per-pack execution evidence separate (A6, A8, A14).
4. Lock production dependencies and evaluate workflow and base-image pinning (A9).
5. Continue extracting HTTP coordination by capability after capturing equivalent route
   contracts. Preserve runtime entry points and automation sources (A7, A12).

No Critical finding was confirmed in this local review. External service permissions, tenancy
guarantees, SLOs, native builds and operational controls need independent evidence.
