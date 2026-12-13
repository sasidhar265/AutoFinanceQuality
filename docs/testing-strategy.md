# Testing strategy

| Layer                         | Entry point                                                                                                                    | Evidence                                                                                                        |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------- |
| Python contracts and services | `python -m pytest --cov=app`                                                                                                   | Counts and branch coverage, temporary stores and mocked providers                                               |
| Static and package            | `make format-check lint type audit`                                                                                            | Linters, advisory scan and clean wheel regression                                                               |
| Repository BDD                | `dotnet test automation/frameworks/repository/QualityLifecycle.Automation.csproj` with explicit local settings                 | ReqnRoll discovery plus isolated TRX and optional Allure                                                        |
| Generated API                 | `RUN_CSHARP_TESTS=1 python -m pytest tests/contract/test_automation_layout.py tests/contract/test_reqnroll_implementations.py` | Generated project runs against a disposable HTTP fixture. A separate harness checks generated binding behavior. |
| Browser                       | `RUN_BROWSER_TESTS=1 python -m pytest`                                                                                         | Opt-in application browser matrix with local fixtures                                                           |
| Mobile web bundle             | `npm ci`, `npm test`, `npm run build -- --development` inside `mobile/`                                                        | Lockfile restore, Node tests and packaged assets                                                                |
| Mobile browser                | `npm run test:ui` inside `mobile/`                                                                                             | Playwright against the disposable local backend                                                                 |
| Native                        | See [mobile testing](mobile-testing.md)                                                                                        | Android and iOS builds, signing and device checks are separate                                                  |

Install Python dev dependencies and .NET 8 before generated C# validation. Use
[repository automation instructions](../automation/README.md) for auth and browser prerequisites.
Use synthetic data, disposable databases, explicit local targets and no live provider credentials.
Filter out external scenarios by name when a target is unavailable and record the exclusions.

The selected repository BDD slice can be repeated against a disposable local FastAPI instance
with synthetic workspace, role and guest settings. Set `USER_SECRETS_ENABLED=false` and use the
local URL and synthetic API token. Narrow the filter further when browser or role settings are
unavailable. With those settings and Playwright Chromium installed, this filter includes the
repository, UI and invalid-target scenarios exercised in the audit.

```bash
dotnet test automation/frameworks/repository/QualityLifecycle.Automation.csproj --list-tests
dotnet test automation/frameworks/repository/QualityLifecycle.Automation.csproj \
  --filter 'FullyQualifiedName!~UnderstandTheRequestedTaskOutcome&FullyQualifiedName!~TC_WEB_001&FullyQualifiedName!~TC_FRAMEWORK_001' \
  --results-directory /tmp/autofinancequality-repository-bdd --logger 'trx;LogFileName=repository.trx'
```

A pack check records which generation inputs produced it, the approved bindings and data files,
the target, discovery count, named scenario outcomes and the results artifact. Compile, discover
and execute each intended slice independently. Generated C# API packs use HttpClient and the
approved quotation template where applicable. A local synthetic HTTP fixture proves runner and
binding behavior. A configured financial target and approved oracle are required for evidence
about quotation behavior.

Selenium UI packs need the declared browser and driver plus expected page behavior. Playwright
workspace checks exercise the host and mobile shell. Native JMeter needs a configured binary and
a safe target. Database packs need separately approved fixtures and isolated connections.
See [shared automation standards](../workspace/automation-standards.md) and the
[script-pack guide](test-script-packs.md).

Inspect failed and not-executed outcomes separately. A missing TRX or zero discovered tests
means execution was unverified. Keep raw diagnostic attachments outside committed evidence.
