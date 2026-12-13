# Operations

For local audit verification, backup/restore commands and the outstanding organizational controls,
see the [DORA readiness assessment](dora-readiness.md). Application controls alone do not establish
DORA compliance.

## Required runtime

- Python 3.11 or newer
- GitHub Copilot CLI enabled by organization policy
- An authenticated Copilot user (`copilot login`) or `COPILOT_GITHUB_TOKEN`

The application deliberately has no fallback AI provider. A Copilot outage, authentication
failure, policy denial, exhausted allowance, or timeout is returned as a controlled error.
`COPILOT_TIMEOUT_SECONDS` limits each isolated specialist call. The larger
`COPILOT_COORDINATOR_TIMEOUT_SECONDS` limits the complete QA Master tool loop and must allow for
sequential automation, findings-driven revision, manual generation, validation, and storage.
It must be at least four times `COPILOT_TIMEOUT_SECONDS`; the default is 1,800 seconds for a
300-second specialist budget. If only the coordinator envelope expires, the application completes
through the same deterministic validation-and-storage recovery workflow. In-flight specialist work
is cancelled and awaited if the coordinator or user stops the request.

## Configuration

Copy `.env.example` to `.env`. Secrets must be supplied through the deployment platform's secret
store and must never be committed. `COPILOT_MODEL` is fixed to `claude-haiku-4.5` and must be allowed by the
organization’s Copilot policy.

Organizational memory is disabled by default. To enable it, supply
`ORGANIZATIONAL_MEMORY_ENCRYPTION_KEY` through the approved secret manager and select
`ORGANIZATIONAL_MEMORY_RETENTION_DAYS` (1–365, default 30). The default path remains
`.agent-memory/test_suites.db`, but its new format is an encrypted snapshot, not a directly
readable SQLite file. Legacy plaintext stores are refused, never silently converted or deleted.
See [memory protection](memory-protection.md) for migration, backup and erasure commands.
Guest entry is a static preview only: history, reports and workspace data require sign-in.

Explicitly accepted test cases are stored beneath `ACCEPTED_OUTPUT_DIRECTORY` (`output` by
default). The server writes manual cases as the reviewer-selected CSV or Excel format, automation
cases as a `.feature` file, and a JSON acceptance receipt containing the reviewer, timestamp,
selected case IDs, suite hash, artifact hashes, and filenames. The directory and files use
restrictive local permissions where supported and are excluded from Git. Back up and retain this
directory according to the approved test-evidence policy.

For production, set `ENVIRONMENT=production`, provide a random `API_AUTH_TOKEN` of at least 32
characters through the secret manager, and set `ALLOWED_HOSTS` to an explicit comma-separated
allowlist. An identity-aware reverse proxy should authenticate users and inject
`Authorization: Bearer <API_AUTH_TOKEN>` only on the trusted upstream connection. Do not expose the
application container directly to users or put the shared upstream token in browser code.

For the built-in browser login, configure `APP_USERNAME`, `APP_PASSWORD`, and `SESSION_SECRET` in
the deployment secret manager. The password must contain at least 12 characters and the signing
secret at least 32. Sessions use signed, expiring, HttpOnly, Secure-in-production,
SameSite=Strict cookies. For enterprise deployment, prefer the approved identity-aware proxy or
SSO and leave the optional built-in credentials unset when the proxy owns interactive identity.

The application bounds request bodies, uploaded files, total concurrent requests, and concurrent
Copilot generations. Tune `MAX_REQUEST_BODY_BYTES`, `MAX_UPLOAD_BYTES`,
`MAX_CONCURRENT_REQUESTS`, `MAX_CONCURRENT_GENERATIONS`, and
`REQUEST_QUEUE_TIMEOUT_SECONDS` from load-test evidence. The request-body limit must be larger than
the upload limit because multipart requests include framing.

## Health and verification

- `GET /api/live` is a process-only liveness probe.
- `GET /api/ready` checks configuration, the selected agent profile, writable storage, enabled
  memory and the external worker when configured. A failed check returns HTTP 503.
- Anonymous `GET /api/health` reports availability and runtime identity. Authorized callers
  also see provider and workspace information.
- `GET /api/generation/{request_id}/events?after={sequence}` returns bounded, incremental agent
  lifecycle events for the matching correlation ID. Events contain agent/action/status summaries,
  never the submitted requirement, generated test data, or credentials.
- `python -m pytest -q` runs the isolated test suite without external AI calls.
- `python -m compileall -q app tests` checks import and syntax integrity.

The health endpoint reports configuration, not upstream Copilot availability. Use a controlled
synthetic generation request for readiness checks only when consuming a premium request is
acceptable.

Terminate TLS and corporate SSO at the approved reverse proxy or ingress. The application emits
HSTS in production and restrictive CSP, framing, MIME-sniffing, referrer, permissions, and
cross-origin headers. Configure request limits at ingress as a second enforcement layer.

Run one application process per container while SQLite memory is enabled. For horizontal scaling,
replace repository-local memory with an approved managed data service or disable memory; do not
share a SQLite file between replicas. Centralize JSON stdout logs and alert on readiness failures,
HTTP 5xx/429/503 rates, latency, Copilot failures, Jira failures, and disk capacity.

## Runtime monitoring

Set `METRICS_TOKEN` to a separate random value of at least 32 visible ASCII characters.
The Render blueprint generates it for new installations. A blank token disables scraping.
Keep the token out of shared TOML, browser code and logs. Configure the ingress to forward
the scraper bearer unchanged on this path. Supply the token through a mounted secret file.
Adapt this Prometheus example to the deployment and load [the alert rules](../monitoring/alerts.yml).

```yaml
rule_files:
  - /etc/prometheus/alerts.yml
scrape_configs:
  - job_name: autofinancequality
    scheme: https
    metrics_path: /api/operations/metrics
    scrape_interval: 15s
    authorization:
      type: Bearer
      credentials_file: /run/secrets/afq_metrics_token
    static_configs:
      - targets: ["quality.example.org"]
```

Use one scrape target per web process. Configure notification routing in your monitoring
system and test delivery before promotion. Check `up`, server errors, capacity rejections
and probe latency per instance. The HTTP histogram includes request queue time. Labels
group requests into web, API, automation, workflow and probe traffic. Scrapes are excluded.
Job counts describe retained rows, so they can decrease as old jobs expire. External worker
health is 1 for a heartbeat within 30 seconds, 0 for stale or missing, and -1 in managed mode.
The external worker writes every five seconds. Start it with the same persistent directory
as the web service before routing traffic. Check disk permissions and worker logs before
resubmitting interrupted jobs. Managed workers start on demand. A healthy web probe cannot
confirm that a subsequent browser or .NET launch will succeed.

## Deployment validation

CI starts the built image with production settings and disposable credentials, then runs
the checks below and the prebuilt ReqnRoll smoke suite. All nine expected scenarios must
pass. The deployment JSON is retained for 14 days. Review the job log for BDD failures.

Export `API_AUTH_TOKEN` and `METRICS_TOKEN` through a trusted secret source in the shell
running the validator. Use the intended service origin only. The HTTPS check sends the
service bearer to the agent registry and the monitoring bearer to metrics and the registry
to verify isolation. It follows no redirects.

```sh
python tools/validate_deployment.py --url https://quality.example.org
python tools/validate_deployment.py --url http://127.0.0.1:8000 --load --workers 4 --samples 40 --p95-ms 750
```

The second command requires an isolated local production-mode server with browser login.
Load is limited to loopback IPs, 1–10 concurrent clients and 20–250 requests per route.
The initial budget requires zero errors and p95 no higher than 750 ms on each of liveness,
readiness, authenticated agent listing and login page retrieval. Each sample opens a new
connection. Inspect `output/deployment.json` or choose a path with `--report`. A failed
smoke check prevents the load phase. Tune these starting thresholds with environment-specific
evidence. This workload excludes AI calls, mutations, Jira, and full browser rendering.
It cannot establish sustained production capacity.

## Release and rollback

Build an immutable image from a reviewed source revision, scan dependencies and the resulting
image, sign it, and deploy by digest. Keep the previous digest deployable for rollback. Before
promotion, verify `/api/live`, `/api/ready`, one controlled synthetic generation, cancellation,
export, and—where enabled—a non-production Jira publish. Database backup and restoration, incident
response, provider outage, credential rotation, and data deletion must be exercised outside this
repository before approval.

## Failure handling

- Never log prompts, generated test data, GitHub tokens, or Jira credentials.
- Return sanitized errors to clients.
- Do not automatically retry generation because retries consume Copilot premium requests.
- Jira publication must remain user initiated and must validate selected case IDs.

## Mandatory Codex and Copilot models

Codex calls always pass `--model gpt-6-astra`; Copilot sessions always select
`claude-haiku-4.5`. Settings normalize legacy or conflicting environment values to
these mandatory assignments, and runtime calls enforce them independently of settings.
Restart the application to load the updated runtime. Legacy Copilot `auto` and
`organization-default` aliases use Haiku; explicit alternative Copilot models are denied.
Generation retries and artifact repairs preserve these assignments. Existing multi-provider
fallback remains available when that workflow is selected; it does not choose alternative
models within Codex or Copilot. Login status does not establish GPT-6 Astra entitlement.

Identifiers: [OpenAI GPT-6 Astra](https://developers.openai.com/api/docs/models/gpt-6-astra)
and [GitHub Copilot CLI](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-programmatic-reference).

## Copilot runtime download and local Python certificates

The Copilot SDK may download its compatible runtime from GitHub before the first
model call. On Python installations without a default CA file or directory, the
application uses certifi's verified root bundle. Existing system roots and explicit
`SSL_CERT_FILE` / `SSL_CERT_DIR` settings are preserved; TLS verification stays enabled.
For corporate certificate authorities, configure your organisation's trusted bundle.

Runtime startup or connection failures return a controlled provider error. The
configured automatic fallback can proceed to another provider; explicit Copilot
requests retain their provider selection. If downloads are unavailable, point
`COPILOT_CLI_PATH` at a compatible installed runtime. Restart the local server after
updating application code or certificate settings.

## Local persistence and future integration

Leave `PERSISTENCE_ROOT` unset to keep the existing SQLite databases, protected memory
and file locations. Preview the configured paths from the application working directory
without opening databases or creating storage directories.

```sh
python -m app.utils.resilience storage-plan
```

To use a mounted local volume later, set the same absolute directory for the web
process and worker, for example `PERSISTENCE_ROOT=/mnt/afq`. Relative user database,
memory, accepted output and log paths resolve under it. Absolute overrides stay in
place. Related databases and profile files follow their respective parent directories.
Reports use `automation-reports` under the root. Shared business rules stay in the repository.
The volume must support SQLite locking and local file locks. Keep the single-host worker model.

Changing paths does not move data or search old reports. Before switching, stop writers,
back up existing stores, copy and verify the data with restricted permissions, and check
the plan again. Starting with an empty directory can create fresh databases. Retain the
previous configuration and snapshot for rollback.

For each ordinary SQLite file in the plan, use fresh destinations for a manual drill.

```sh
python -m app.utils.resilience backup /path/to/users.db /secure/users-bundle
python -m app.utils.resilience restore /secure/users-bundle /isolated/users-drill
```

These commands cover one database per run. Coordinate snapshots across stores while
writers are stopped. Back up protected memory as an opaque file, retain its encryption
key separately and include the file directories in a protected backup. Verify a full
restore in isolation. Scheduling, off-site retention and key custody remain operator tasks.

### Adding a backend

Implement the required methods in a subclass of `LocalPersistence` and register the
instance as `provider` in `app/repositories/persistence.py`. Override only the stores
being replaced. For managed users, implement `Accounts` and preserve case-insensitive
uniqueness, password hashes and session revocation on account changes. Bootstrap
authentication remains in the application. Update the inventory, readiness checks and
`Recovery` implementation for the new backend. A remote database still needs a driver,
schema migrations, data transfer and recovery tests before cutover.
