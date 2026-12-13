"""Per-process HTTP telemetry with fixed label sets and no request data."""

import time

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    ProcessCollector,
    generate_latest,
)
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import Settings
from app.repositories import persistence

METRICS_PATH = "/api/operations/metrics"


def traffic_group(path: str) -> str:
    if path in {"/api/health", "/api/live", "/api/ready"}:
        return "probe"
    if path.startswith("/api/automation/"):
        return "automation"
    if path.startswith(("/api/generate", "/api/agent/", "/api/workflow/")):
        return "workflow"
    if path.startswith("/api/"):
        return "api"
    return "web"


def worker_available(settings: Settings) -> bool:
    if not settings.automation_external_worker:
        return True
    heartbeat = settings.organizational_memory_path.with_name("automation-worker.heartbeat")
    try:
        return 0 <= time.time() - heartbeat.stat().st_mtime < 30
    except OSError:
        return False


class RuntimeMetrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        ProcessCollector(registry=self.registry)
        self.requests = Counter(
            "afq_http_requests",
            "Completed HTTP requests",
            ["group", "status"],
            registry=self.registry,
        )
        self.latency = Histogram(
            "afq_http_duration_seconds",
            "Time through response completion",
            ["group"],
            buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 180, 900),
            registry=self.registry,
        )
        self.inflight = Gauge(
            "afq_http_inflight", "HTTP requests including capacity waits", registry=self.registry
        )
        self.queue_age = Gauge(
            "afq_automation_job_age_seconds",
            "Age of the active job, including queue time",
            registry=self.registry,
        )
        self.queue_ok = Gauge(
            "afq_automation_store_readable",
            "Automation state could be read",
            registry=self.registry,
        )
        self.worker = Gauge(
            "afq_external_worker_up", "External worker heartbeat is current", registry=self.registry
        )
        self.jobs = Gauge(
            "afq_automation_jobs",
            "Jobs in the retained history by status",
            ["status"],
            registry=self.registry,
        )

    def scrape(self, settings: Settings) -> bytes:
        if settings.automation_external_worker:
            self.worker.set(int(worker_available(settings)))
        else:
            self.worker.set(-1)
        counts: dict[str, int] = {}
        try:
            counts, age = persistence.provider.jobs(settings).statistics()
            self.queue_ok.set(1)
        except OSError:
            self.queue_ok.set(0)
            age = float("nan")
        for status in ("queued", "running", "stopping", "cancelled", "passed", "failed", "error"):
            self.jobs.labels(status).set(counts.get(status, 0))
        self.queue_age.set(age)
        return bytes(generate_latest(self.registry))


class MonitorHTTP:
    def __init__(self, app: ASGIApp, metrics: RuntimeMetrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] == METRICS_PATH:
            await self.app(scope, receive, send)
            return
        group = traffic_group(scope["path"])
        started = time.perf_counter()
        status = 500

        async def observe(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        self.metrics.inflight.inc()
        try:
            await self.app(scope, receive, observe)
        except BaseException:
            status = 500
            raise
        finally:
            self.metrics.inflight.dec()
            self.metrics.requests.labels(group, str(status)).inc()
            self.metrics.latency.labels(group).observe(time.perf_counter() - started)
