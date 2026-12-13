"""Persistent accounts created and managed by administrators."""

import hashlib
import hmac
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from typing import Any

from app.core.config import Settings
from app.repositories import persistence

USER_SCHEMA = """(
            username TEXT PRIMARY KEY COLLATE NOCASE,
            display_name TEXT NOT NULL, password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('admin', 'test_lead', 'ba',
                'functional_tester', 'automation_tester', 'non_functional_tester')),
            enabled INTEGER NOT NULL DEFAULT 1, version INTEGER NOT NULL DEFAULT 1,
            first_name TEXT NOT NULL DEFAULT '', last_name TEXT NOT NULL DEFAULT ''
        )"""


def migrate_user_schema(connection: sqlite3.Connection) -> None:
    connection.execute(f"CREATE TABLE IF NOT EXISTS users {USER_SCHEMA}")
    columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
    if "first_name" not in columns:
        connection.execute("BEGIN IMMEDIATE")
        columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
    if "first_name" not in columns:
        connection.execute("ALTER TABLE users ADD COLUMN first_name TEXT NOT NULL DEFAULT ''")
        connection.execute("ALTER TABLE users ADD COLUMN last_name TEXT NOT NULL DEFAULT ''")
        for row in connection.execute("SELECT username, display_name FROM users").fetchall():
            first, _, last = row["display_name"].partition(" ")
            connection.execute(
                "UPDATE users SET first_name = ?, last_name = ? WHERE username = ?",
                (first, last, row["username"]),
            )
    schema = connection.execute("SELECT sql FROM sqlite_master WHERE name = 'users'").fetchone()[0]
    if "'ba'" not in schema:
        if not connection.in_transaction:
            connection.execute("BEGIN IMMEDIATE")
        schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'users'"
        ).fetchone()[0]
        if "'ba'" not in schema:
            connection.execute(f"CREATE TABLE users_roles {USER_SCHEMA}")
            connection.execute("""INSERT INTO users_roles
                SELECT username, display_name, password_hash,
                    CASE role WHEN 'user' THEN 'test_lead' ELSE role END,
                    enabled, version + 1, first_name, last_name FROM users""")
            connection.execute("DROP TABLE users")
            connection.execute("ALTER TABLE users_roles RENAME TO users")


@contextmanager
def database(settings: Settings) -> Iterator[sqlite3.Connection]:
    path = settings.user_database_path
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.row_factory = sqlite3.Row
        migrate_user_schema(connection)
        yield connection


def get_user(settings: Settings, username: str) -> dict[str, Any] | None:
    if username.casefold() == settings.app_username.casefold():
        return {
            "username": settings.app_username,
            "display_name": settings.app_display_name or settings.app_username,
            "role": "admin",
            "enabled": True,
            "version": 0,
            "managed": False,
        }
    return persistence.provider.accounts(settings).get(username)


class SQLiteAccounts:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def get(self, username: str) -> dict[str, Any] | None:
        with database(self.settings) as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE username = ?", (username,)
            ).fetchone()
        return dict(row) | {"managed": True} if row else None

    def list_users(self) -> list[dict[str, Any]]:
        with database(self.settings) as connection:
            rows = connection.execute("SELECT * FROM users ORDER BY username").fetchall()
        return [dict(row) | {"managed": True} for row in rows]

    def create(
        self, username: str, first: str, last: str, hashed: str, role: str, enabled: bool
    ) -> None:
        try:
            with database(self.settings) as connection:
                connection.execute(
                    "INSERT INTO users (username, display_name, password_hash, role, enabled, "
                    "first_name, last_name, version) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        username,
                        f"{first} {last}",
                        hashed,
                        role,
                        enabled,
                        first,
                        last,
                        secrets.randbits(52) + 1,
                    ),
                )
        except sqlite3.IntegrityError as error:
            raise persistence.DuplicateUsername from error

    def change_access(self, username: str, enabled: bool, role: str | None) -> None:
        with database(self.settings) as connection:
            connection.execute(
                "UPDATE users SET enabled = ?, role = COALESCE(?, role), version = version + 1 "
                "WHERE username = ? AND (enabled != ? OR role != COALESCE(?, role))",
                (enabled, role, username, enabled, role),
            )

    def update(
        self, username: str, first: str, last: str, role: str, enabled: bool, hashed: str | None
    ) -> None:
        with database(self.settings) as connection:
            connection.execute(
                "UPDATE users SET first_name = ?, last_name = ?, display_name = ?, "
                "role = ?, enabled = ?, password_hash = COALESCE(?, password_hash), "
                "version = version + 1 WHERE username = ?",
                (first, last, f"{first} {last}", role, enabled, hashed, username),
            )

    def delete(self, username: str) -> None:
        with database(self.settings) as connection:
            connection.execute("DELETE FROM users WHERE username = ?", (username,))


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1)
    return f"{salt}:{digest.hex()}"


def authenticate(settings: Settings, username: str, password: str) -> dict[str, Any] | None:
    user = get_user(settings, username)
    if user and not user["managed"]:
        valid = hmac.compare_digest(password.encode(), settings.app_password_value.encode())
    else:
        # Perform a password derivation even for unknown accounts.
        stored = user["password_hash"] if user else "00" * 16 + ":" + "00" * 64
        valid = hmac.compare_digest(password_hash(password, stored.split(":")[0]), stored)
    return user if user and user["enabled"] and valid else None


def public_user(user: dict[str, Any]) -> dict[str, Any]:
    result = {key: user[key] for key in ("username", "display_name", "role", "enabled", "managed")}
    first, _, last = user["display_name"].partition(" ")
    result.update(first_name=user.get("first_name", first), last_name=user.get("last_name", last))
    return result
