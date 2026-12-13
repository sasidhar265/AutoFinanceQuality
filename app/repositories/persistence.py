"""Storage composition for HTTP, background jobs and the recovery CLI.

Only local implementations ship. Import stores lazily so selecting a provider
never opens a database or initializes the web application.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from app.agents.output_agent import OutputAgent
    from app.core.config import Settings
    from app.repositories.file_knowledge import FileKnowledgeStore
    from app.repositories.memory import OrganizationalMemory
    from app.services.accepted_outputs import AcceptedOutputService
    from app.services.appearance import AppearanceStore
    from app.services.automation_jobs import AutomationJobs
    from app.services.dashboard import DashboardStore
    from app.services.domain_profiles import DomainProfileStore
    from app.services.knowledge_agents import KnowledgeAgentStore
    from app.services.stlc import LifecycleStore
    from app.services.usage import UsageStore


class DuplicateUsername(Exception):
    """A concurrent insert claimed the same username."""


class Accounts(Protocol):
    """Managed accounts only. Bootstrap identity and authentication stay in the app."""

    def get(self, username: str) -> dict[str, Any] | None: ...
    def list_users(self) -> list[dict[str, Any]]: ...
    def create(
        self, username: str, first: str, last: str, hashed: str, role: str, enabled: bool
    ) -> None: ...
    def change_access(self, username: str, enabled: bool, role: str | None) -> None: ...
    def update(
        self, username: str, first: str, last: str, role: str, enabled: bool, hashed: str | None
    ) -> None: ...
    def delete(self, username: str) -> None: ...


class Recovery(Protocol):
    def backup_database(self, source: Path, destination: Path) -> dict[str, Any]: ...
    def restore_database(self, bundle: Path, destination: Path) -> dict[str, Any]: ...


class LocalPersistence:
    def accounts(self, settings: Settings) -> Accounts:
        from app.repositories.users import SQLiteAccounts

        return SQLiteAccounts(settings)

    def lifecycle(self, settings: Settings) -> LifecycleStore:
        from app.services.stlc import LifecycleStore

        return LifecycleStore(settings.organizational_memory_path)

    def appearance(self, settings: Settings) -> AppearanceStore:
        from app.services.appearance import AppearanceStore

        return AppearanceStore(settings.user_database_path)

    def profiles(self, settings: Settings) -> DomainProfileStore:
        from app.services.domain_profiles import DomainProfileStore

        return DomainProfileStore(settings.user_database_path)

    def knowledge(self, settings: Settings) -> KnowledgeAgentStore | FileKnowledgeStore:
        if settings.knowledge_directory is not None:
            from app.repositories.file_knowledge import FileKnowledgeStore

            return FileKnowledgeStore(settings.knowledge_directory)

        from app.services.knowledge_agents import KnowledgeAgentStore

        return KnowledgeAgentStore(settings.user_database_path)

    def dashboard(self, memory_path: Path) -> DashboardStore:
        from app.services.dashboard import DashboardStore

        return DashboardStore(memory_path)

    def usage(self, memory_path: Path) -> UsageStore:
        from app.services.usage import UsageStore

        return UsageStore(memory_path)

    def jobs(self, settings: Settings) -> AutomationJobs:
        from app.services.automation_jobs import AutomationJobs

        return AutomationJobs(settings)

    def purge_memory(self, settings: Settings) -> None:
        if settings.organizational_memory_enabled and settings.organizational_memory_path.is_file():
            with closing(settings.memory_protection.connect(settings.organizational_memory_path)):
                pass

    def memory(self, settings: Settings) -> OrganizationalMemory:
        from app.repositories.memory import OrganizationalMemory

        return OrganizationalMemory(
            settings.organizational_memory_path,
            enabled=settings.organizational_memory_enabled,
            protection=settings.memory_protection,
        )

    def outputs(self, memory: OrganizationalMemory) -> OutputAgent:
        from app.agents.output_agent import OutputAgent

        return OutputAgent(memory.path, memory.enabled, protection=memory.protection)

    def accepted(self, settings: Settings) -> AcceptedOutputService:
        from app.services.accepted_outputs import AcceptedOutputService

        return AcceptedOutputService(settings.accepted_output_directory, settings.agent_profile)

    def reports(self, settings: Settings) -> Path:
        if settings.persistence_root is not None:
            return settings.persistence_root / "automation-reports"
        return settings.automation_project_path.resolve().parent / "TestResults" / "Reports"

    def storage_plan(self, settings: Settings) -> dict[str, Any]:
        """Describe local paths without opening stores or creating directories."""
        from app.services.workspace_policy import RULES_PATH

        users = settings.user_database_path
        memory = settings.organizational_memory_path
        return {
            "backend": "local",
            "automated_backups": False,
            "sqlite": {
                "users": str(users),
                "appearance": str(users.with_name("appearance.db")),
                "domain_profiles": str(users.with_name("domain_profiles.db")),
                **(
                    {}
                    if settings.knowledge_directory
                    else {"knowledge_agents": str(users.with_name("knowledge_agents.db"))}
                ),
                "usage": str(memory.with_name("usage.db")),
                "dashboard": str(memory.with_name("dashboard.db")),
                "automation_jobs": str(memory.with_name("automation-jobs.db")),
                "lifecycle": str(memory.resolve().parent / "stlc.db"),
            },
            "protected_memory": {
                "path": str(memory),
                "enabled": settings.organizational_memory_enabled,
            },
            "files": {
                **(
                    {"knowledge_agents": str(settings.knowledge_directory / "registry.json")}
                    if settings.knowledge_directory
                    else {}
                ),
                "accepted_outputs": str(settings.accepted_output_directory),
                "reports": str(self.reports(settings)),
                "profile_rules": str(users.parent / "profile-rules"),
                "profile_baselines": str(users.parent / "profile-baselines"),
                "shared_rules": str(RULES_PATH),
            },
        }

    def recovery(self) -> Recovery:
        from app import recovery

        return recovery


# Register a reviewed replacement here. Never resolve a module name from user input.
provider = LocalPersistence()
