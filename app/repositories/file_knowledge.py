"""Local knowledge registry. Only the active published revision is eligible for retrieval."""

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from uuid import uuid4

from filelock import FileLock, Timeout

from app.services.knowledge_agents import (
    KnowledgeAgentError,
    KnowledgeDefinition,
    ReviewAction,
    check_context_limit,
    now,
)

Record = dict[str, Any]


class FileKnowledgeStore:
    def __init__(self, directory: Path):
        self.path = directory / "registry.json"

    def _read(self) -> Record:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"version": 1, "agents": {}, "events": []}
        except (ValueError, OSError) as error:
            raise KnowledgeAgentError(503, "Cannot read knowledge registry") from error
        if not isinstance(data, dict) or data.get("version") != 1:
            raise KnowledgeAgentError(503, "Unsupported knowledge registry version")
        return data

    @contextmanager
    def _write(self) -> Iterator[Record]:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            with FileLock(str(self.path) + ".lock", timeout=10):
                data = self._read()
                yield data
                with NamedTemporaryFile(
                    "w", encoding="utf-8", dir=self.path.parent, delete=False
                ) as temp:
                    try:
                        json.dump(data, temp, ensure_ascii=False)
                        temp.flush()
                        os.fsync(temp.fileno())
                        temp.close()
                        os.replace(temp.name, self.path)
                    finally:
                        Path(temp.name).unlink(missing_ok=True)
        except Timeout as error:
            raise KnowledgeAgentError(503, "Knowledge registry is busy") from error

    @staticmethod
    def _agent(data: Record, identifier: str) -> Record:
        if identifier not in data["agents"]:
            raise KnowledgeAgentError(404, "Knowledge agent not found")
        agent: Record = data["agents"][identifier]
        return agent

    @staticmethod
    def _item(agent: Record) -> Record:
        active = agent["active"]
        published = agent["revisions"][active - 1] if active else None
        if published:
            if (
                published["status"] != "published"
                or not published["reviewed_by"]
                or published["revision"] != active
            ):
                raise KnowledgeAgentError(503, "Invalid knowledge publication")
            KnowledgeDefinition.model_validate(published["definition"])
        return {"id": agent["id"], "latest": agent["revisions"][-1], "published": published}

    @staticmethod
    def _event(data: Record, identifier: str, revision: int, action: str, actor: str) -> None:
        events = data["events"]
        events.append(
            dict(
                id=len(events) + 1,
                agent_id=identifier,
                revision=revision,
                action=action,
                actor=actor,
                at=now(),
            )
        )

    def inventory(self) -> list[Record]:
        return [self._item(a) for a in reversed(self._read()["agents"].values())]

    def history(self, agent_id: str) -> Record:
        data = self._read()
        return {
            "revisions": self._agent(data, agent_id)["revisions"][::-1],
            "events": [e for e in reversed(data["events"]) if e["agent_id"] == agent_id],
        }

    def draft(
        self,
        definition: KnowledgeDefinition,
        actor: str,
        agent_id: str | None = None,
        expected: int | None = None,
    ) -> Record:
        with self._write() as data:
            if agent_id is None:
                if len(data["agents"]) >= 200:
                    raise KnowledgeAgentError(409, "The knowledge agent limit has been reached")
                agent_id = uuid4().hex
                data["agents"][agent_id] = {"id": agent_id, "active": None, "revisions": []}
            elif len(self._agent(data, agent_id)["revisions"]) != expected:
                raise KnowledgeAgentError(
                    409, "This agent changed. Reload before saving your edits"
                )
            agent = self._agent(data, agent_id)
            revision = len(agent["revisions"]) + 1
            agent["revisions"].append(
                dict(
                    agent_id=agent_id,
                    revision=revision,
                    definition=definition.model_dump(),
                    status="draft",
                    created_at=now(),
                    created_by=actor,
                    reviewed_by=None,
                    reviewed_at=None,
                    review_note=None,
                )
            )
            self._event(data, agent_id, revision, "draft_saved", actor)
            return self._item(agent)

    def review(self, agent_id: str, action: ReviewAction, actor: str) -> Record:
        with self._write() as data:
            agent = self._agent(data, agent_id)
            latest = agent["revisions"][-1]
            if latest["revision"] != action.revision or latest["status"] != "draft":
                raise KnowledgeAgentError(409, "Review the latest revision while it is a draft")
            if len(action.note.strip()) < 10:
                raise KnowledgeAgentError(422, "Record a review note of at least 10 characters")
            KnowledgeDefinition.model_validate(latest["definition"])
            latest.update(
                status="reviewed",
                reviewed_by=actor,
                reviewed_at=now(),
                review_note=action.note.strip(),
            )
            self._event(data, agent_id, action.revision, "reviewed", actor)
            return self._item(agent)

    def publish(
        self, agent_id: str, revision: int, actor: str, *, rollback: bool = False
    ) -> Record:
        with self._write() as data:
            agent = self._agent(data, agent_id)
            revisions = agent["revisions"]
            if not 1 <= revision <= len(revisions):
                raise KnowledgeAgentError(404, "Revision not found")
            row = revisions[revision - 1]
            if (rollback and row["status"] != "published") or (
                not rollback and (revision != len(revisions) or row["status"] != "reviewed")
            ):
                raise KnowledgeAgentError(
                    409, "Use the latest reviewed revision or roll back to a published revision"
                )
            active = [
                self._item(a)["published"]["definition"]
                for a in data["agents"].values()
                if a["active"] and a["id"] != agent_id
            ]
            check_context_limit(KnowledgeDefinition.model_validate(row["definition"]), active)
            row["status"] = "published"
            agent["active"] = revision
            self._event(data, agent_id, revision, "rolled_back" if rollback else "published", actor)
            return self._item(agent)

    def withdraw(self, agent_id: str, revision: int, actor: str) -> Record:
        with self._write() as data:
            agent = self._agent(data, agent_id)
            if agent["active"] != revision:
                raise KnowledgeAgentError(
                    409, "The published revision changed. Reload before withdrawing"
                )
            agent["active"] = None
            self._event(data, agent_id, revision, "withdrawn", actor)
            return self._item(agent)

    def delete(self, agent_id: str, expected: int, actor: str) -> None:
        with self._write() as data:
            agent = self._agent(data, agent_id)
            if agent["active"] or len(agent["revisions"]) != expected:
                raise KnowledgeAgentError(
                    409, "Withdraw the current publication and reload before deleting"
                )
            del data["agents"][agent_id]
            self._event(data, agent_id, expected, "deleted", actor)
