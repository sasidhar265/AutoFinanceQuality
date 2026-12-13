"""Safe logging, request correlation, HTTP controls, and generation cancellation."""

import asyncio
import atexit
import base64
import contextvars
import hashlib
import hmac
import json
import logging
import re
import time
import traceback
from collections import deque
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from http.cookies import SimpleCookie
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler
from pathlib import Path
from queue import Full, Queue
from threading import Lock
from types import TracebackType
from typing import cast
from urllib.parse import parse_qs
from uuid import uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.auth import (
    GUEST_COOKIE,
    SESSION_COOKIE,
    guest_request_allowed,
    valid_guest_session,
    valid_session,
)
from app.core.config import Settings
from app.core.monitoring import METRICS_PATH

request_id_context: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
logger = logging.getLogger(__name__)
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def format_safe_exception(exception_type: type[BaseException], trace: TracebackType) -> str:
    """Format exception type and call locations without messages or source payload literals."""
    frames = traceback.extract_tb(trace)
    locations = "\n".join(f"{frame.filename}:{frame.lineno} in {frame.name}" for frame in frames)
    return f"{exception_type.__name__}\n{locations}"


@dataclass(frozen=True)
class LogEntry:
    timestamp: str
    level: str
    logger: str
    message: str
    request_id: str
    exception: str
    details: dict[str, str]


class InMemoryLogHandler(logging.Handler):
    """Keep a bounded, payload-free log view for local UI diagnostics."""

    def __init__(self, capacity: int = 1000) -> None:
        super().__init__()
        self._entries: deque[LogEntry] = deque(maxlen=capacity)
        self._lock = Lock()

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(record, "log_file_only", False):
            return
        exception = ""
        if record.exc_info and record.exc_info[2]:
            exception = format_safe_exception(record.exc_info[0], record.exc_info[2])
        entry = LogEntry(
            timestamp=datetime.fromtimestamp(record.created, UTC).isoformat(
                timespec="milliseconds"
            ),
            level=record.levelname,
            logger=record.name,
            message=record.getMessage(),
            request_id=getattr(record, "request_id_override", request_id_context.get()),
            exception=exception,
            details=getattr(record, "event_details", {}),
        )
        with self._lock:
            self._entries.append(entry)

    def search(self, request_id: str = "", limit: int = 100) -> list[dict[str, object]]:
        with self._lock:
            entries = list(self._entries)
        if request_id:
            entries = [entry for entry in entries if entry.request_id == request_id]
        return [asdict(entry) for entry in reversed(entries[-limit:])]

    def resize(self, capacity: int) -> None:
        with self._lock:
            self._entries = deque(self._entries, maxlen=capacity)


ui_log_handler = InMemoryLogHandler()


class JsonFormatter(logging.Formatter):
    """Small dependency-free JSON formatter for centralized log ingestion."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id_override", request_id_context.get()),
        }
        details = getattr(record, "event_details", None)
        if details:
            payload["details"] = details
        if record.exc_info:
            if record.exc_info[0] and record.exc_info[2]:
                payload["exception"] = format_safe_exception(record.exc_info[0], record.exc_info[2])
        return json.dumps(payload, separators=(",", ":"))


class NonBlockingConsoleHandler(QueueHandler):
    """Keep a stalled console from blocking request handling or cancellation."""

    listener: QueueListener | None = None

    def prepare(self, record: logging.LogRecord) -> logging.LogRecord:
        prepared = cast(logging.LogRecord, super().prepare(record))
        prepared.request_id_override = getattr(
            record, "request_id_override", request_id_context.get()
        )
        return prepared

    def enqueue(self, record: logging.LogRecord) -> None:
        try:
            self.queue.put_nowait(record)
        except Full:
            # The bounded in-memory UI log remains available when console output stalls.
            pass


_console_handler: NonBlockingConsoleHandler | None = None
_file_handler: NonBlockingConsoleHandler | None = None
_detailed_logging_enabled = True


def configure_file_logging(settings: Settings) -> NonBlockingConsoleHandler | None:
    """Write the same safe structured events to bounded rotating JSONL files."""
    if settings.log_file_path is None:
        return None
    path = settings.log_file_path
    path.parent.mkdir(parents=True, exist_ok=True)
    output = RotatingFileHandler(
        path,
        maxBytes=settings.log_file_max_bytes,
        backupCount=settings.log_file_backup_count,
        encoding="utf-8",
    )
    queue: Queue[logging.LogRecord] = Queue(maxsize=10000)
    handler = NonBlockingConsoleHandler(queue)
    handler.setFormatter(JsonFormatter())
    listener = QueueListener(queue, output)
    listener.start()
    handler.listener = listener
    atexit.register(listener.stop)
    return handler


def configure_logging(
    level: str = "INFO", json_logs: bool = True, *, settings: Settings | None = None
) -> None:
    global _console_handler, _file_handler, _detailed_logging_enabled
    if _console_handler is None:
        console = logging.StreamHandler()
        queue: Queue[logging.LogRecord] = Queue(maxsize=1000)
        _console_handler = NonBlockingConsoleHandler(queue)
        listener = QueueListener(queue, console)
        listener.start()
    # Format on the producer thread to preserve safe exception formatting and context.
    _console_handler.setFormatter(
        JsonFormatter()
        if json_logs
        else logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(ui_log_handler)
    root.addHandler(_console_handler)
    if settings is not None:
        _detailed_logging_enabled = settings.detailed_logs_enabled
        ui_log_handler.resize(settings.log_ui_capacity)
        if _file_handler is None:
            _file_handler = configure_file_logging(settings)
        if _file_handler is not None:
            root.addHandler(_file_handler)
    root.setLevel(level.upper())


@dataclass(frozen=True)
class ActiveGeneration:
    task: asyncio.Task[object]
    operation: str
    started_at: float


class GenerationCancellationRegistry:
    """Track and cancel user-controlled long-running generation requests."""

    def __init__(self) -> None:
        self._tasks: dict[str, ActiveGeneration] = {}

    def register(self, request_id: str, operation: str = "test_case_generation") -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks[request_id] = ActiveGeneration(task, operation, time.perf_counter())
            logger.info(
                "generation_started operation=%s",
                operation,
                extra={
                    "event_details": {
                        "operation": operation,
                        "state": "running",
                        "initiator": "user",
                    }
                },
            )

    def unregister(self, request_id: str) -> None:
        self._tasks.pop(request_id, None)

    def cancel(self, request_id: str) -> bool:
        active = self._tasks.get(request_id)
        if active is None or active.task.done():
            return False
        duration_ms = round((time.perf_counter() - active.started_at) * 1000, 2)
        active.task.cancel("Generation stopped by the user")
        logger.warning(
            "generation_stopped operation=%s outcome=cancel_requested duration_ms=%s",
            active.operation,
            duration_ms,
            extra={
                "request_id_override": request_id,
                "event_details": {
                    "operation": active.operation,
                    "outcome": "cancel_requested",
                    "elapsed_ms": str(duration_ms),
                    "task_state": "cancelling",
                    "initiated_by": "user",
                    "provider_session_cleanup": "initiated",
                },
            },
        )
        return True


generation_cancellations = GenerationCancellationRegistry()


@dataclass(frozen=True)
class LifecycleEvent:
    sequence: int
    timestamp: str
    agent: str
    action: str
    status: str
    summary: str


class LifecycleEventRegistry:
    """Keep bounded, payload-free agent activity for live UI inspection."""

    def __init__(self, request_capacity: int = 200, events_per_request: int = 250) -> None:
        self._request_capacity = request_capacity
        self._events_per_request = events_per_request
        self._events: dict[str, deque[LifecycleEvent]] = {}
        self._order: deque[str] = deque()
        self._completed: set[str] = set()
        self._lock = Lock()

    def start(self, request_id: str) -> None:
        with self._lock:
            if request_id not in self._events:
                while len(self._events) >= self._request_capacity and self._order:
                    expired = self._order.popleft()
                    self._events.pop(expired, None)
                    self._completed.discard(expired)
                self._events[request_id] = deque(maxlen=self._events_per_request)
                self._order.append(request_id)
                self._completed.discard(request_id)

    def publish(
        self,
        request_id: str,
        agent: str,
        action: str,
        status: str,
        summary: str,
    ) -> None:
        self.start(request_id)
        with self._lock:
            if request_id in self._completed:
                return
            events = self._events[request_id]
            events.append(
                LifecycleEvent(
                    sequence=(events[-1].sequence + 1) if events else 1,
                    timestamp=datetime.now(UTC).isoformat(),
                    agent=agent,
                    action=action,
                    status=status,
                    summary=summary,
                )
            )

    def complete(self, request_id: str) -> None:
        with self._lock:
            if request_id in self._events:
                self._completed.add(request_id)

    def read(self, request_id: str, after: int = 0) -> dict[str, object]:
        with self._lock:
            events = list(self._events.get(request_id, ()))
            complete = request_id in self._completed
        return {
            "request_id": request_id,
            "events": [asdict(event) for event in events if event.sequence > after],
            "complete": complete,
        }


lifecycle_events = LifecycleEventRegistry()


def publish_lifecycle_event(agent: str, action: str, status: str, summary: str) -> None:
    """Publish against the active correlation ID without recording request content."""
    request_id = request_id_context.get()
    if request_id != "-":
        lifecycle_events.publish(request_id, agent, action, status, summary)
        if not _detailed_logging_enabled:
            return
        logger.info(
            "agent_activity agent=%s action=%s status=%s",
            agent,
            action,
            status,
            extra={"event_details": {"agent": agent, "action": action, "status": status}},
        )


class OrganizationHttpMiddleware:
    """Enforce API access, resource bounds, safe logs, and browser protections."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings
        self._request_slots = asyncio.Semaphore(settings.max_concurrent_requests)
        self._generation_slots = asyncio.Semaphore(settings.max_concurrent_generations)

    @staticmethod
    async def _reject(send: Send, status: int, detail: str, request_id: str) -> None:
        logger.warning(
            "request_rejected status=%s reason=%s",
            status,
            detail,
            extra={
                "request_id_override": request_id,
                "event_details": {"status": str(status), "reason": detail},
            },
        )
        body = json.dumps({"detail": detail}, separators=(",", ":")).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"cache-control", b"no-store"),
                    (b"x-request-id", request_id.encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"www-authenticate", b"Bearer"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    def _authorized(self, scope: Scope, headers: dict[bytes, bytes]) -> bool:
        expected = self.settings.api_auth_token_value
        path = str(scope.get("path", ""))
        if path == METRICS_PATH:
            secret = self.settings.metrics_token.get_secret_value()
            scheme, _, value = headers.get(b"authorization", b"").partition(b" ")
            return bool(
                secret
                and scheme.lower() == b"bearer"
                and hmac.compare_digest(value, secret.encode())
            )
        public_paths = {
            "/login",
            "/guest",
            "/api/auth/login",
            "/api/health",
            "/api/live",
            "/api/ready",
        }
        if path in public_paths or (path.startswith("/static/") and not path.endswith(".html")):
            return True
        if self.settings.direct_workspace_access:
            return True
        cookie = SimpleCookie()
        try:
            cookie.load(headers.get(b"cookie", b"").decode("latin-1"))
        except ValueError:
            cookie.clear()
        session = cookie.get(SESSION_COOKIE)
        if session is not None and valid_session(session.value, self.settings):
            return True
        supplied = headers.get(b"authorization", b"")
        scheme, separator, token = supplied.partition(b" ")
        if (
            expected
            and separator
            and scheme.lower() == b"bearer"
            and token.isascii()
            and hmac.compare_digest(token, expected.encode())
        ):
            return True
        guest = cookie.get(GUEST_COOKIE)
        if guest is not None:
            if not valid_guest_session(guest.value, self.settings):
                return False
            allowed = guest_request_allowed(path, str(scope.get("method", "GET")))
            scope["guest_access_denied"] = not allowed
            return allowed
        if not path.startswith("/api/") and path not in {"/docs", "/openapi.json"}:
            return not self.settings.browser_login_enabled
        if not expected:
            return not self.settings.browser_login_enabled
        return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        supplied = headers.get(b"x-request-id", b"").decode("ascii", "ignore")
        request_id = supplied if _SAFE_REQUEST_ID.fullmatch(supplied) else str(uuid4())
        token = request_id_context.set(request_id)
        started = time.perf_counter()
        started_at = datetime.now(UTC).isoformat(timespec="milliseconds")
        status_code = 500
        slot_acquired = False
        generation_slot_acquired = False
        if self.settings.detailed_logs_enabled and str(scope.get("path", "")).startswith("/api/"):
            logger.info(
                "request_started method=%s path=%s",
                scope.get("method"),
                scope.get("path"),
                extra={
                    "log_file_only": True,
                    "event_details": {
                        "method": str(scope.get("method", "")),
                        "path": str(scope.get("path", "")),
                        "state": "started",
                    },
                },
            )

        content_length = headers.get(b"content-length", b"0")
        try:
            declared_length = int(content_length)
        except ValueError:
            declared_length = -1

        if declared_length < 0:
            await self._reject(send, 400, "Invalid Content-Length header", request_id)
            request_id_context.reset(token)
            return
        if declared_length > self.settings.max_request_body_bytes:
            await self._reject(send, 413, "Request body exceeds the configured limit", request_id)
            request_id_context.reset(token)
            return
        if not self._authorized(scope, headers):
            if scope.get("guest_access_denied"):
                await self._reject(
                    send,
                    403,
                    "This operation requires sign-in.",
                    request_id,
                )
                request_id_context.reset(token)
                return
            if not str(scope.get("path", "")).startswith("/api/"):
                await send(
                    {
                        "type": "http.response.start",
                        "status": 303,
                        "headers": [
                            (b"location", b"/login"),
                            (b"cache-control", b"no-store"),
                            (b"x-request-id", request_id.encode()),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": b""})
                request_id_context.reset(token)
                return
            await self._reject(send, 401, "Authentication required", request_id)
            request_id_context.reset(token)
            return

        try:
            await asyncio.wait_for(
                self._request_slots.acquire(),
                timeout=self.settings.request_queue_timeout_seconds,
            )
            slot_acquired = True
        except TimeoutError:
            await self._reject(send, 503, "Server is at request capacity", request_id)
            request_id_context.reset(token)
            return

        generation_paths = {
            "/api/workflow/stories",
            "/api/workflow/scenarios",
            "/api/workflow/test-cases",
            "/api/generate",
            "/api/agent/run",
            "/api/generate/document",
            "/api/generate/expand",
            "/api/step-definitions/reqnroll",
        }
        if scope.get("method") == "POST" and scope.get("path") in generation_paths:
            try:
                await asyncio.wait_for(
                    self._generation_slots.acquire(),
                    timeout=self.settings.request_queue_timeout_seconds,
                )
                generation_slot_acquired = True
            except TimeoutError:
                self._request_slots.release()
                slot_acquired = False
                await self._reject(send, 503, "Generation capacity is currently full", request_id)
                request_id_context.reset(token)
                return

        received_bytes = 0

        async def bounded_receive() -> Message:
            nonlocal received_bytes
            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > self.settings.max_request_body_bytes:
                    raise RequestBodyTooLarge
            return message

        async def send_with_headers(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                response_headers = list(message.get("headers", []))
                if scope.get("path", "").startswith("/api/"):
                    response_headers = [
                        (key, value)
                        for key, value in response_headers
                        if key.lower() != b"cache-control"
                    ]
                    response_headers.append((b"cache-control", b"no-store"))
                content_security_policy = (
                    b"default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                    b"form-action 'self'; object-src 'none'; img-src 'self' data:; "
                    b"script-src 'self'; style-src 'self' 'unsafe-inline'"
                )
                if scope.get("path") == "/static/auto-finance-uk.html" and status_code in {
                    200,
                    304,
                }:
                    # Allow this exact script while retaining the single-file export.
                    guide = Path(__file__).parents[1] / "static" / "auto-finance-uk.html"
                    script = (
                        guide.read_text(encoding="utf-8")
                        .partition("<script>")[2]
                        .partition("</script>")[0]
                    )
                    digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest())
                    content_security_policy = content_security_policy.replace(
                        b"script-src 'self'", b"script-src 'self' 'sha256-" + digest + b"'"
                    )
                    content_security_policy = content_security_policy.replace(
                        b"frame-ancestors 'none'", b"frame-ancestors 'self'"
                    )
                if not self.settings.is_production and scope.get("path") == "/redoc":
                    content_security_policy = (
                        b"default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                        b"form-action 'self'; object-src 'none'; img-src 'self' data:; "
                        b"script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                        b"style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net"
                    )
                preview_frame = (
                    scope.get("path") in {"/", "/project-dashboard"}
                    and status_code == 200
                    and parse_qs(scope.get("query_string", b"").decode("ascii", "ignore")).get(
                        "appearance-preview"
                    )
                    == ["1"]
                )
                same_origin_frame = (
                    scope.get("path") == "/static/auto-finance-uk.html" or preview_frame
                )
                if preview_frame:
                    content_security_policy = content_security_policy.replace(
                        b"frame-ancestors 'none'", b"frame-ancestors 'self'"
                    )
                response_headers.extend(
                    [
                        (b"x-request-id", request_id.encode("ascii")),
                        (b"x-content-type-options", b"nosniff"),
                        (
                            b"x-frame-options",
                            b"SAMEORIGIN" if same_origin_frame else b"DENY",
                        ),
                        (b"referrer-policy", b"no-referrer"),
                        (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                        (
                            b"content-security-policy",
                            content_security_policy,
                        ),
                        (b"cross-origin-opener-policy", b"same-origin"),
                        (b"cross-origin-resource-policy", b"same-origin"),
                    ]
                )
                if self.settings.is_production:
                    response_headers.append(
                        (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
                    )
                message["headers"] = response_headers
            await send(message)

        try:
            await self.app(scope, bounded_receive, send_with_headers)
        except RequestBodyTooLarge:
            status_code = 413
            await self._reject(send, 413, "Request body exceeds the configured limit", request_id)
        except asyncio.CancelledError:
            status_code = 499
            raise
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            log = (
                logger.error
                if status_code >= 500
                else logger.warning
                if status_code >= 400
                else logger.info
            )
            log(
                "request_complete method=%s path=%s status=%s duration_ms=%s",
                scope.get("method"),
                scope.get("path"),
                status_code,
                duration_ms,
                extra={
                    "event_details": {
                        "method": str(scope.get("method", "")),
                        "path": str(scope.get("path", "")),
                        "status": str(status_code),
                        "duration_ms": str(duration_ms),
                        "started_at": started_at,
                        "received_bytes": str(received_bytes),
                    }
                },
            )
            if slot_acquired:
                self._request_slots.release()
            if generation_slot_acquired:
                self._generation_slots.release()
            request_id_context.reset(token)


class RequestBodyTooLarge(Exception):
    """Internal signal raised when a streamed body crosses the configured maximum."""
