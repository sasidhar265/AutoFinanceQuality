import asyncio
import os
import time
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.automation_worker import publish_heartbeat
from app.core.config import Settings
from app.core.monitoring import MonitorHTTP, RuntimeMetrics, worker_available
from app.main import readiness
from app.services.automation_jobs import AutomationJobs
from tools.validate_deployment import origin, summary
from tools.verify_smoke_results import verify


@pytest.fixture
def config(tmp_path):
    return Settings(
        _env_file=None,
        organizational_memory_enabled=False,
        automation_external_worker=False,
        organizational_memory_path=tmp_path / "memory.db",
        user_database_path=tmp_path / "users.db",
    )


@pytest.mark.parametrize("token", ["short", "a" * 32, " " * 32, "ü" * 32])
def test_monitoring_requires_distinct_visible_token(token):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, api_auth_token="a" * 32, metrics_token=token)


@pytest.mark.asyncio
async def test_request_series_are_bounded_and_cleanup_on_failure(config):
    metrics = RuntimeMetrics()
    send = AsyncMock()

    async def failed(scope, receive, send):
        raise RuntimeError("sensitive body")

    async def rejected(scope, receive, send):
        await send({"type": "http.response.start", "status": 429})

    scope = {
        "type": "http",
        "path": "/api/automation/runs/private-id",
        "query_string": b"token=private",
    }
    with pytest.raises(RuntimeError):
        await MonitorHTTP(failed, metrics)(scope, AsyncMock(), send)
    await MonitorHTTP(rejected, metrics)(scope, AsyncMock(), send)
    output = metrics.scrape(config)
    assert b'group="automation",status="500"} 1.0' in output
    assert b'group="automation",status="429"} 1.0' in output
    assert b'afq_http_duration_seconds_count{group="automation"} 2.0' in output
    assert b"afq_http_inflight 0.0" in output
    assert b"private" not in output and b"sensitive" not in output


def test_scrape_does_not_create_or_mutate_job_state(config):
    jobs = AutomationJobs(config)
    metrics = RuntimeMetrics()
    assert b"afq_automation_store_readable 1.0" in metrics.scrape(config)
    assert not jobs.path.exists()
    identifier = jobs.submit("private-owner", None)
    with jobs.transaction() as db:
        db.execute("UPDATE jobs SET created=0")
    output = metrics.scrape(config)
    assert b'afq_automation_jobs{status="queued"} 1.0' in output
    assert b"private-owner" not in output and identifier.encode() not in output
    jobs.path.write_bytes(b"invalid database")
    assert b"afq_automation_store_readable 0.0" in metrics.scrape(config)


@pytest.mark.asyncio
async def test_external_worker_heartbeat_controls_readiness(config):
    assert worker_available(config)
    settings = config.model_copy(update={"automation_external_worker": True})
    assert not worker_available(settings)
    task = asyncio.create_task(publish_heartbeat(settings))
    try:
        async with asyncio.timeout(3):
            while not worker_available(settings):
                await asyncio.sleep(0.01)
        assert readiness(settings)["ready"]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    stale = time.time() - 31
    os.utime(
        settings.organizational_memory_path.with_name("automation-worker.heartbeat"), (stale, stale)
    )
    with pytest.raises(HTTPException) as failure:
        readiness(settings)
    assert failure.value.status_code == 503
    assert not failure.value.detail["checks"]["worker"]


def test_storage_failure_blocks_readiness(config):
    config.user_database_path.write_text("not a directory")
    settings = config.model_copy(update={"user_database_path": config.user_database_path / "x.db"})
    with pytest.raises(HTTPException) as failure:
        readiness(settings)
    assert failure.value.status_code == 503
    assert not failure.value.detail["checks"]["storage"]


def test_load_and_smoke_targets_are_restricted():
    assert origin("https://staging.example", False).hostname == "staging.example"
    assert origin("http://127.0.0.1:8000", True).port == 8000
    for url in ("https://staging.example", "http://127.0.0.1@host", "http://127.0.0.1/path"):
        with pytest.raises(ValueError):
            origin(url, True)
    with pytest.raises(ValueError):
        origin("http://staging.example", False)


def test_nearest_rank_gate_fails_for_errors_or_slow_p95():
    batch = [(n, True) for n in range(1, 21)]
    assert summary(batch, 19)["p95_ms"] == 19
    assert summary(batch, 19)["passed"]
    assert not summary(batch, 18)["passed"]
    assert not summary([*batch, (1, False)], 100)["passed"]


@pytest.mark.parametrize(
    "row",
    [
        "",
        '<UnitTestResult outcome="NotExecuted"/>',
        '<UnitTestResult testName="TC_API_001" outcome="Passed"/>',
    ],
)
def test_missing_scenarios_block_release(tmp_path, row):
    path = tmp_path / "result.trx"
    path.write_text(f"<TestRun><Results>{row}</Results></TestRun>")
    with pytest.raises(ValueError):
        verify(path)
