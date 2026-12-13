"""Signed browser sessions checked against current account access."""

import base64
import hashlib
import hmac
import secrets
import time

from app.core.config import Settings
from app.repositories.users import get_user

SESSION_COOKIE = "quality_lifecycle_session"
GUEST_COOKIE = "quality_lifecycle_guest"
GUEST_SESSION_MAX_SECONDS = 10 * 60
GUEST_GENERATION_PATH = "/api/workflow/guest-generation"
GUEST_PAGES = frozenset({"/"})
GUEST_READ_PATHS = GUEST_PAGES | {
    "/api/auth/profile",
    "/api/automation/languages",
}


def issue_guest_session(settings: Settings) -> str:
    deadline = settings.temporary_guest_access_until
    if not settings.temporary_guest_access_active or deadline is None:
        raise ValueError("Guest access is unavailable")
    expires = min(int(deadline.timestamp()), int(time.time()) + GUEST_SESSION_MAX_SECONDS)
    payload = f"guest.{expires}.{secrets.token_hex(16)}"
    signature = hmac.new(
        settings.session_secret_value.encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    return f"{payload}.{signature}"


def guest_session_expiry(value: str, settings: Settings) -> int | None:
    if not valid_guest_session(value, settings):
        return None
    try:
        expires = value.split(".")[1]
        return int(expires)
    except ValueError:
        return None


def valid_guest_session(value: str, settings: Settings) -> bool:
    if not value or not settings.session_secret_value or not settings.temporary_guest_access_active:
        return False
    try:
        payload, signature = value.rsplit(".", 1)
        marker, expires, *_ = payload.split(".")
        expected = hmac.new(
            settings.session_secret_value.encode(), payload.encode(), hashlib.sha256
        ).hexdigest()
        return (
            marker == "guest"
            and int(expires) > time.time()
            and hmac.compare_digest(signature.encode(), expected.encode())
        )
    except ValueError:
        return False


def guest_request_allowed(path: str, method: str) -> bool:
    if path in {"/logout", "/api/auth/logout", GUEST_GENERATION_PATH} and method == "POST":
        return True
    return method in {"GET", "HEAD"} and path in GUEST_READ_PATHS


def issue_browser_session(username: str, settings: Settings) -> str:
    user = get_user(settings, username)
    return _sign_session(
        username, user["version"] if user else -1, settings, settings.session_ttl_seconds
    )


def issue_runner_session(settings: Settings) -> str:
    """Bind each production run to a managed tester and its current account version."""
    username = settings.automation_runner_username
    user = get_user(settings, username) if username and settings.browser_login_enabled else None
    if (
        not user
        or not user["managed"]
        or not user["enabled"]
        or user["role"] != "automation_tester"
    ):
        raise ValueError("Configure AUTOMATION_RUNNER_USERNAME with an enabled automation tester.")
    ttl = min(settings.session_ttl_seconds, int(settings.automation_timeout_seconds) + 30)
    return _sign_session(username, user["version"], settings, ttl)


def _sign_session(username: str, version: int, settings: Settings, ttl: int) -> str:
    expires = int(time.time()) + ttl
    encoded_user = base64.urlsafe_b64encode(username.encode()).decode().rstrip("=")
    payload = f"{encoded_user}.{expires}.{version}"
    signature = hmac.new(
        settings.session_secret_value.encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    return f"{payload}.{signature}"


def session_username(value: str, settings: Settings) -> str | None:
    if not value or not settings.browser_login_enabled:
        return None
    try:
        fields = value.split(".")
        if len(fields) == 3:
            encoded_user, expires_text, supplied_signature = fields
            version = "0"
        else:
            encoded_user, expires_text, version, supplied_signature = fields
        expires = int(expires_text)
        username = base64.urlsafe_b64decode(encoded_user + "=" * (-len(encoded_user) % 4)).decode()
    except (ValueError, UnicodeError):
        return None
    if expires < int(time.time()):
        return None
    payload = value.rsplit(".", 1)[0]
    expected = hmac.new(
        settings.session_secret_value.encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(supplied_signature.encode(), expected.encode()):
        return None
    user = get_user(settings, username)
    if not user or not user["enabled"] or str(user["version"]) != version:
        return None
    return str(user["username"])


def valid_session(value: str, settings: Settings) -> bool:
    return session_username(value, settings) is not None
