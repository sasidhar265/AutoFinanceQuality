"""Administrator-only account management and current-user identity."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.core.auth import (
    GUEST_COOKIE,
    SESSION_COOKIE,
    guest_session_expiry,
    session_username,
    valid_guest_session,
)
from app.core.config import Settings, get_settings
from app.core.roles import Role, capabilities
from app.repositories import persistence
from app.repositories.users import get_user, password_hash, public_user

router = APIRouter()
Config = Annotated[Settings, Depends(get_settings)]


def current_user(request: Request, settings: Config) -> dict[str, Any]:
    username = session_username(request.cookies.get(SESSION_COOKIE, ""), settings)
    user = get_user(settings, username) if username else None
    if user is None and valid_guest_session(request.cookies.get(GUEST_COOKIE, ""), settings):
        return {
            "username": "temporary-guest",
            "display_name": "Guest",
            "role": "guest",
            "enabled": True,
            "managed": False,
        }
    if user is None and not settings.browser_login_enabled and not settings.api_auth_token_value:
        return {
            "username": settings.app_username,
            "display_name": "Local administrator",
            "role": "admin",
            "enabled": True,
            "managed": False,
        }
    if user is None:
        raise HTTPException(401, "Sign in to access your account")
    return user


def require_admin(user: Annotated[dict[str, Any], Depends(current_user)]) -> dict[str, Any]:
    if user["role"] != "admin":
        raise HTTPException(403, "Only administrators can manage users")
    return user


Admin = Annotated[dict[str, Any], Depends(require_admin)]


class NewUser(BaseModel):
    username: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.@-]*$")
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=12, max_length=256)
    role: Role = "functional_tester"
    enabled: bool = True


class UserAccess(BaseModel):
    enabled: bool
    role: Role | None = None


@router.get("/api/auth/profile", include_in_schema=False)
def profile(
    request: Request, user: Annotated[dict[str, Any], Depends(current_user)], settings: Config
) -> dict[str, Any]:
    parts = user["display_name"].split()
    initials = (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper() if parts else "?"
    guest_expiry = guest_session_expiry(request.cookies.get(GUEST_COOKIE, ""), settings)
    return public_user(user) | {
        "capabilities": capabilities(user["role"]),
        "initials": initials,
        "is_admin": user["role"] == "admin",
        "is_guest": user["role"] == "guest",
        "session_required": settings.browser_login_enabled or user["role"] == "guest",
        "guest_access_until": datetime.fromtimestamp(guest_expiry, UTC).isoformat()
        if guest_expiry and user["role"] == "guest"
        else None,
    }


@router.get("/admin/users", include_in_schema=False)
def users_page(admin: Admin) -> FileResponse:
    return FileResponse(
        Path(__file__).parents[1] / "static" / "users.html", headers={"Cache-Control": "no-store"}
    )


@router.get("/api/admin/users")
def list_users(settings: Config, admin: Admin) -> list[dict[str, Any]]:
    rows = persistence.provider.accounts(settings).list_users()
    bootstrap = get_user(settings, settings.app_username)
    assert bootstrap is not None
    return [public_user(bootstrap)] + [public_user(row) for row in rows]


@router.post("/api/admin/users", status_code=201)
def create_user(payload: NewUser, settings: Config, admin: Admin) -> dict[str, Any]:
    if not payload.first_name.strip() or not payload.last_name.strip():
        raise HTTPException(422, "First and last names cannot be blank")
    if get_user(settings, payload.username):
        raise HTTPException(409, "Username already exists")
    try:
        persistence.provider.accounts(settings).create(
            payload.username,
            payload.first_name.strip(),
            payload.last_name.strip(),
            password_hash(payload.password),
            payload.role,
            payload.enabled,
        )
    except persistence.DuplicateUsername as error:
        raise HTTPException(409, "Username already exists") from error
    created = get_user(settings, payload.username)
    assert created is not None
    return public_user(created)


@router.patch("/api/admin/users/{username}/access")
def update_access(
    username: str, payload: UserAccess, settings: Config, admin: Admin
) -> dict[str, Any]:
    user = get_user(settings, username)
    if user is None:
        raise HTTPException(404, "User not found")
    if not user["managed"] or username.casefold() == admin["username"].casefold():
        raise HTTPException(409, "You cannot change your own access or the initial admin account")
    persistence.provider.accounts(settings).change_access(username, payload.enabled, payload.role)
    updated = get_user(settings, username)
    assert updated is not None
    return public_user(updated)


class UserUpdate(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    role: Role
    enabled: bool
    password: str | None = Field(default=None, min_length=12, max_length=256)


@router.patch("/api/admin/users/{username}")
def update_user(
    username: str, payload: UserUpdate, settings: Config, admin: Admin
) -> dict[str, Any]:
    user = get_user(settings, username)
    if user is None:
        raise HTTPException(404, "User not found")
    if not user["managed"] or username.casefold() == admin["username"].casefold():
        raise HTTPException(409, "You cannot edit your own account or the initial admin account")
    first, last = payload.first_name.strip(), payload.last_name.strip()
    if not first or not last:
        raise HTTPException(422, "First and last names cannot be blank")
    hashed = password_hash(payload.password) if payload.password is not None else None
    persistence.provider.accounts(settings).update(
        username, first, last, payload.role, payload.enabled, hashed
    )
    updated = get_user(settings, username)
    assert updated is not None
    return public_user(updated)


@router.delete("/api/admin/users/{username}")
def delete_user(username: str, settings: Config, admin: Admin) -> dict[str, bool]:
    user = get_user(settings, username)
    if user is None:
        raise HTTPException(404, "User not found")
    if not user["managed"] or username.casefold() == admin["username"].casefold():
        raise HTTPException(409, "You cannot delete your own account or the initial admin account")
    persistence.provider.accounts(settings).delete(username)
    return {"deleted": True}
