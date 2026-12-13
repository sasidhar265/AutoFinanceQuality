"""Single-host, durable admission and status for fixed repository checks."""

import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from filelock import FileLock

from app.core.config import Settings


class BusyError(Exception):
    pass


class AutomationJobs:
    def __init__(self, settings: Settings):
        self.path = settings.organizational_memory_path.with_name("automation-jobs.db")

    def statistics(self) -> tuple[dict[str, int], float]:
        """Read queue counts and active job age without initializing the database."""
        path = self.path.resolve()
        counts: dict[str, int] = {}
        age = 0.0
        try:
            if path.exists():
                with closing(
                    sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.25)
                ) as db:
                    for status, count, created in db.execute(
                        "SELECT status, count(*), min(CASE WHEN slot=1 THEN created END) "
                        "FROM jobs GROUP BY status"
                    ):
                        counts[status] = count
                        if created is not None:
                            age = max(0, time.time() - created)
        except sqlite3.Error as exc:
            raise OSError("Queue statistics unavailable") from exc
        return counts, age

    def lock(self, name: str) -> FileLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        return FileLock(str(self.path.with_suffix(f".{name}.lock")), timeout=0, thread_local=False)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, created REAL NOT NULL,
                timeout INTEGER, status TEXT NOT NULL, progress TEXT, result TEXT,
                slot INTEGER UNIQUE DEFAULT 1)""")
            db.execute(
                "UPDATE jobs SET slot=NULL,status='error',result=? "
                "WHERE slot=1 AND status='queued' AND created<?",
                (
                    json.dumps({"error": "Worker unavailable. Queue deadline exceeded."}),
                    time.time() - 60,
                ),
            )
            yield db

    def submit(self, owner: str, timeout: int | None) -> str:
        identifier = uuid4().hex
        with self.transaction() as db:
            if db.execute("SELECT 1 FROM jobs WHERE slot=1").fetchone():
                raise BusyError
            db.execute(
                "DELETE FROM jobs WHERE rowid NOT IN "
                "(SELECT rowid FROM jobs ORDER BY rowid DESC LIMIT 199)"
            )
            db.execute(
                "INSERT INTO jobs(id,owner,created,timeout,status) VALUES(?,?,?,?,'queued')",
                (identifier, owner, time.time(), timeout),
            )
        return identifier

    def active(self) -> dict[str, Any] | None:
        if not self.path.is_file():
            return None
        with self.transaction() as db:
            row = db.execute("SELECT * FROM jobs WHERE slot=1").fetchone()
            return dict(row) if row else None

    def dashboard(self) -> list[dict[str, Any]]:
        row = self.active()
        if not row:
            return []
        return [
            dict(
                id=row["id"],
                request_id=row["id"],
                operation="repository_checks",
                status=row["status"],
                started_at=datetime.fromtimestamp(row["created"], UTC).isoformat(),
                duration_ms=round((time.time() - row["created"]) * 1000),
                progress=row["progress"] or row["status"].capitalize(),
            )
        ]

    def lookup(
        self, identifier: str, owner: str | None, *, cancel: bool = False
    ) -> dict[str, Any] | None:
        with self.transaction() as db:
            row = db.execute(
                "SELECT * FROM jobs WHERE id=? AND (? IS NULL OR owner=?)",
                (identifier, owner, owner),
            ).fetchone()
            if not row:
                return None
            status = row["status"]
            if cancel and row["slot"]:
                status = "cancelled" if status == "queued" else "stopping"
                db.execute(
                    "UPDATE jobs SET status=?,slot=?,progress=NULL WHERE id=?",
                    (status, None if status == "cancelled" else 1, identifier),
                )
            return {
                "id": identifier,
                "status": status,
                "progress": row["progress"],
                "result": json.loads(row["result"]) if row["result"] else None,
            }

    def start(self, identifier: str) -> bool:
        with self.transaction() as db:
            return (
                db.execute(
                    "UPDATE jobs SET status='running' WHERE id=? AND status='queued'", (identifier,)
                ).rowcount
                == 1
            )

    def progress(self, identifier: str, summary: str) -> bool:
        with self.transaction() as db:
            return (
                db.execute(
                    "UPDATE jobs SET progress=? WHERE id=? AND status='running'",
                    (summary, identifier),
                ).rowcount
                == 1
            )

    def finish(self, identifier: str, status: str, result: dict[str, Any]) -> None:
        with self.transaction() as db:
            db.execute(
                "UPDATE jobs SET slot=NULL,status=?,progress=NULL,result=? WHERE id=? AND slot=1",
                (status, json.dumps(result), identifier),
            )
