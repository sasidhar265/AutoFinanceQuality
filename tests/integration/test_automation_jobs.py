"""Admission, process coordination and lifecycle of background repository checks."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

import pytest
from filelock import Timeout

from app.api import automation_routes
from app.automation_worker import execute_one
from app.core.config import Settings
from app.services.automation_jobs import AutomationJobs, BusyError
from app.services.dashboard import DashboardStore


@pytest.fixture
def config(tmp_path):
    return Settings(_env_file=None, organizational_memory_path=tmp_path / "memory.db")


def test_single_slot_across_connections_and_owner_controls(config):
    def submit(_):
        try:
            return AutomationJobs(config).submit("owner", 10)
        except BusyError:
            return None

    with ThreadPoolExecutor(max_workers=5) as pool:
        identifiers = list(filter(None, pool.map(submit, range(5))))
    (identifier,) = identifiers
    jobs = AutomationJobs(config)
    assert jobs.lookup(identifier, "other", cancel=True) is None
    assert jobs.dashboard()[0]["status"] == "queued"
    assert jobs.lookup(identifier, "owner", cancel=True)["status"] == "cancelled"
    assert not jobs.start(identifier)
    assert jobs.submit("other", None) != identifier


def test_expired_queue_releases_slot(config):
    jobs = AutomationJobs(config)
    identifier = jobs.submit("owner", None)
    with jobs.transaction() as db:
        db.execute("UPDATE jobs SET created=0")
    assert jobs.active() is None
    assert jobs.lookup(identifier, "owner")["status"] == "error"
    assert jobs.submit("owner", None) != identifier


@pytest.mark.asyncio
async def test_interrupted_job_not_replayed(config, monkeypatch):
    jobs = AutomationJobs(config)
    identifier = jobs.submit("owner", None)
    jobs.start(identifier)
    mocked = AsyncMock()
    monkeypatch.setattr(automation_routes.AutomationExecutionAgent, "run", mocked)
    with jobs.lock("worker"):
        await execute_one(config)
        assert jobs.active()["status"] == "running"
    await execute_one(config)
    assert jobs.lookup(identifier, None)["status"] == "error"
    mocked.assert_not_awaited()


@pytest.mark.asyncio
async def test_running_cancellation_releases_project_after_cleanup(config, monkeypatch):
    jobs = AutomationJobs(config)
    identifier = jobs.submit("owner", 42)
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def run(self, request):
        assert request.timeout_seconds == 42
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(automation_routes.AutomationExecutionAgent, "run", run)
    worker = asyncio.create_task(execute_one(config))
    await asyncio.wait_for(started.wait(), 3)
    with pytest.raises(Timeout), jobs.lock("project"):
        pytest.fail("Project must remain locked")
    assert jobs.lookup(identifier, "owner", cancel=True)["status"] == "stopping"
    await asyncio.wait_for(worker, 3)
    assert stopped.is_set()
    assert jobs.lookup(identifier, "owner")["status"] == "cancelled"
    assert not jobs.dashboard()
    with jobs.lock("project"):
        record = DashboardStore(config.organizational_memory_path).snapshot()["history"][0]
        assert record["id"] == record["request_id"] == identifier
        assert record["status"] == "cancelled"
