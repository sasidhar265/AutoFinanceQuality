"""Execute repository checks outside the HTTP process. No command or suite comes from the queue."""

import asyncio
import logging
import signal
import sys
from contextlib import suppress

from filelock import Timeout

from app.core.config import Settings, get_settings
from app.repositories import persistence

logger = logging.getLogger(__name__)


async def execute_one(settings: Settings) -> None:
    from fastapi import HTTPException

    from app.api.automation_routes import run_automation
    from app.core.observability import lifecycle_events, request_id_context
    from app.schemas.models import AutomationRunRequest

    jobs = persistence.provider.jobs(settings)
    if not jobs.active():
        return
    try:
        guard = jobs.lock("worker")
        guard.acquire()
    except Timeout:
        return
    try:
        job = jobs.active()
        if not job:
            return
        identifier = job["id"]
        if job["status"] != "queued":
            jobs.finish(
                identifier,
                "error",
                {"error": "Worker interrupted. Submit a new run."},
            )
            return
        if not jobs.start(identifier):
            return
        token = request_id_context.set(identifier)
        task = asyncio.create_task(
            run_automation(
                AutomationRunRequest(timeout_seconds=job["timeout"]), settings, job_id=identifier
            )
        )
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=0.5)
                events = lifecycle_events.read(identifier).get("events")
                summary = (
                    events[-1]["summary"]
                    if isinstance(events, list) and events
                    else "Starting BDD runner"
                )
                if not task.done() and not jobs.progress(identifier, summary):
                    task.cancel()
                    break
            report = await task
            jobs.finish(identifier, report.status, report.model_dump(mode="json"))
        except HTTPException as error:
            jobs.finish(
                identifier,
                "cancelled" if error.status_code == 499 else "error",
                {"error": str(error.detail)},
            )
        except asyncio.CancelledError:
            jobs.finish(identifier, "cancelled", {"error": "Worker stopped."})
            raise
        except Exception:
            logger.exception("automation_job_failed")
            jobs.finish(identifier, "error", {"error": "Automation worker failed."})
        finally:
            request_id_context.reset(token)
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    finally:
        guard.release()


async def supervise(settings: Settings) -> None:
    """Start a fresh interpreter for each job, including queued work after a restart."""
    jobs = persistence.provider.jobs(settings)
    while True:
        await asyncio.sleep(0.5)
        try:
            if not await asyncio.to_thread(jobs.active):
                continue
            with jobs.lock("supervisor"):
                process = await asyncio.create_subprocess_exec(
                    sys.executable, "-m", "app.automation_worker", "--once"
                )
                try:
                    await process.wait()
                except asyncio.CancelledError:
                    with suppress(ProcessLookupError):
                        process.terminate()
                    await process.wait()
                    raise
                if process.returncode:
                    logger.error("automation_worker_exit code=%s", process.returncode)
                    await asyncio.sleep(5)
        except Timeout:
            continue
        except Exception:
            logger.exception("automation_supervision_failed")
            await asyncio.sleep(5)


async def publish_heartbeat(settings: Settings) -> None:
    heartbeat = settings.organizational_memory_path.with_name("automation-worker.heartbeat")
    heartbeat.parent.mkdir(parents=True, exist_ok=True)
    while True:
        await asyncio.to_thread(heartbeat.touch)
        await asyncio.sleep(5)


async def main() -> None:
    current = asyncio.current_task()
    if current and sys.platform != "win32":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, current.cancel)
    settings = get_settings()
    if "--once" in sys.argv:
        await execute_one(settings)
        return
    async with asyncio.TaskGroup() as group:
        group.create_task(publish_heartbeat(settings))
        while True:
            await execute_one(settings)
            await asyncio.sleep(0.5)


if __name__ == "__main__":
    with suppress(asyncio.CancelledError):
        asyncio.run(main())
