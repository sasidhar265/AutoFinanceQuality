"""Expire organisational knowledge at startup and hourly while the app is running."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.automation_worker import supervise
from app.core.config import Settings, get_settings
from app.repositories import persistence

logger = logging.getLogger(__name__)


def purge_memory(settings: Settings) -> None:
    persistence.provider.purge_memory(settings)


async def retention_worker(settings: Settings) -> None:
    while True:
        await asyncio.sleep(3600)
        try:
            await asyncio.to_thread(purge_memory, settings)
        except Exception:
            # Storage/key exceptions must never publish payloads or secret values.
            logger.error("memory_retention_failed; operator attention required")


@asynccontextmanager
async def memory_lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    # Refuse to serve an enabled but unreadable/legacy memory store.
    await asyncio.to_thread(purge_memory, settings)
    tasks = [asyncio.create_task(retention_worker(settings))]
    if not settings.automation_external_worker:
        tasks.append(asyncio.create_task(supervise(settings)))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
