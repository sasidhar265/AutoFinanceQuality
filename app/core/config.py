from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.repositories.protected_memory import MemoryProtection

from pydantic import AwareDatetime, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from app.core.model_policy import CODEX_MODEL, COPILOT_MODEL
from app.core.runtime_config import DEFAULT_RUNTIME_CONFIG_PATH, RuntimeConfigSource
from app.repositories.user_secrets import DEFAULT_USER_SECRETS_ID, UserSecretsSource


def canonical_agent_profile(profile: str) -> str:
    """Keep existing configurations and saved selections usable after the rename."""
    return "autofinancequality" if profile == "testpilot" else profile


class Settings(BaseSettings):
    @field_validator("agent_profile")
    @classmethod
    def normalize_agent_profile(cls, value: str) -> str:
        return canonical_agent_profile(value)

    @field_validator("copilot_model", mode="before")
    @classmethod
    def enforce_copilot_model(cls, value: object) -> str:
        return COPILOT_MODEL

    @field_validator("codex_model", mode="before")
    @classmethod
    def enforce_codex_model(cls, value: object) -> str:
        return CODEX_MODEL

    @field_validator("automation_project_path")
    @classmethod
    def relocate_repository_project(cls, value: Path) -> Path:
        root = Path(__file__).resolve().parents[2]
        if value.resolve() == root / "automation/QualityLifecycle.Automation.csproj":
            replacement = Path(
                "automation/frameworks/repository/QualityLifecycle.Automation.csproj"
            )
            return root / replacement if value.is_absolute() else replacement
        return value

    environment: str = "development"
    runtime_config_path: Path | None = DEFAULT_RUNTIME_CONFIG_PATH
    tree_sitter_diagnostics_enabled: bool = True
    auto_finance_domain_enabled: bool = True
    auto_finance_domain_path: Path = (
        Path(__file__).resolve().parents[2] / "workspace/auto-finance-domain.toml"
    )
    user_secrets_enabled: bool = False
    user_secrets_id: str = DEFAULT_USER_SECRETS_ID
    quality_lifecycle_base_url: str = ""
    log_level: str = "INFO"
    json_logs: bool = True
    detailed_logs_enabled: bool = True
    log_file_path: Path | None = Path(".agent-memory/logs/application.jsonl")
    log_file_max_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)
    log_file_backup_count: int = Field(default=5, ge=0, le=100)
    log_ui_capacity: int = Field(default=5000, ge=200, le=100000)
    metrics_token: SecretStr = SecretStr("")
    api_auth_token: SecretStr = SecretStr("")
    app_username: str = "admin"
    app_display_name: str = ""
    persistence_root: Path | None = None
    user_database_path: Path = Path(".agent-memory/users.db")
    app_password: SecretStr = SecretStr("")
    session_secret: SecretStr = SecretStr("")
    browser_login_required: bool = True
    session_ttl_seconds: int = Field(default=8 * 60 * 60, ge=300, le=7 * 24 * 60 * 60)
    temporary_guest_access_until: AwareDatetime | None = None
    allowed_hosts: str = "localhost,127.0.0.1,testserver"
    max_request_body_bytes: int = Field(default=16 * 1024 * 1024, ge=1024)
    max_upload_bytes: int = Field(default=15 * 1024 * 1024, ge=1024)
    max_concurrent_requests: int = Field(default=20, ge=1, le=1000)
    max_concurrent_generations: int = Field(default=2, ge=1, le=100)
    automation_project_path: Path = Path(
        "automation/frameworks/repository/QualityLifecycle.Automation.csproj"
    )
    api_base_url: str = ""
    api_bearer_token: SecretStr = SecretStr("")
    api_fixture_file: str = ""
    api_request_method: str = ""
    api_request_path: str = ""
    automation_timeout_seconds: float = Field(default=900, gt=0, le=3600)
    automation_external_worker: bool = False
    automation_skip_build: bool = False
    automation_runner_username: str = ""
    automation_test_timeout_seconds: int = Field(default=60, ge=1, le=3600)
    allure_executable: str = "allure"
    allure_timeout_seconds: float = Field(default=120, gt=0, le=600)
    request_queue_timeout_seconds: float = Field(default=2.0, gt=0, le=60)
    model_directed_runtime_enabled: bool = True
    copilot_github_token: str = ""
    copilot_model: str = COPILOT_MODEL
    copilot_timeout_seconds: float = 300
    copilot_coordinator_timeout_seconds: float = Field(default=1800, gt=0, le=3600)
    copilot_working_directory: Path = Path.cwd()
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = "gpt-5.4"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_timeout_seconds: float = Field(default=300, gt=0, le=1800)
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = "gemini-3.8-flash"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_timeout_seconds: float = Field(default=300, gt=0, le=1800)
    codex_executable: str = "codex"
    codex_model: str = CODEX_MODEL
    codex_timeout_seconds: float = Field(default=300, gt=0, le=1800)
    codex_artifact_timeout_seconds: float = Field(default=900, gt=0, le=1800)
    agent_profile: str = "auto-finance-quotation"
    requirements_baseline_path: Path = Path("workspace/requirements-baseline.json")
    organizational_memory_enabled: bool = False
    organizational_memory_encryption_key: SecretStr = SecretStr("")
    organizational_memory_retention_days: int = Field(default=30, ge=1, le=365)
    knowledge_directory: Path | None = None
    knowledge_semantic_enabled: bool = False
    organizational_memory_path: Path = Path(".agent-memory/test_suites.db")
    accepted_output_directory: Path = Path("output")
    jira_base_url: str = ""
    jira_email: str = ""
    jira_api_token: str = ""
    jira_acceptance_criteria_fields: str = ""

    @property
    def memory_protection(self) -> "MemoryProtection":
        from app.repositories.protected_memory import MemoryProtection

        return MemoryProtection(
            self.organizational_memory_encryption_key.get_secret_value(),
            self.organizational_memory_retention_days,
        )

    @property
    def jira_acceptance_criteria_field_list(self) -> list[str]:
        """Optional Jira custom-field IDs/names that contain acceptance criteria."""
        return [
            value.strip()
            for value in self.jira_acceptance_criteria_fields.split(",")
            if value.strip()
        ]

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        runtime_config = RuntimeConfigSource(
            settings_cls, init_settings, env_settings, dotenv_settings
        )
        return (
            init_settings,
            env_settings,
            UserSecretsSource(settings_cls, dotenv_settings, runtime_config),
            dotenv_settings,
            file_secret_settings,
            runtime_config,
        )

    @property
    def is_production(self) -> bool:
        return self.environment.casefold() == "production"

    @property
    def api_auth_token_value(self) -> str:
        return self.api_auth_token.get_secret_value()

    @property
    def app_password_value(self) -> str:
        return self.app_password.get_secret_value()

    @property
    def session_secret_value(self) -> str:
        return self.session_secret.get_secret_value()

    @property
    def openai_api_key_value(self) -> str:
        return self.openai_api_key.get_secret_value()

    @property
    def gemini_api_key_value(self) -> str:
        return self.gemini_api_key.get_secret_value()

    @property
    def direct_workspace_access(self) -> bool:
        return (
            not self.browser_login_required
            and not self.is_production
            and not self.api_auth_token_value
        )

    @property
    def browser_login_enabled(self) -> bool:
        return not self.direct_workspace_access and bool(
            self.app_password_value and self.session_secret_value
        )

    @field_validator("temporary_guest_access_until", mode="before")
    @classmethod
    def empty_guest_deadline(cls, value: object) -> object:
        return None if value == "" else value

    @property
    def temporary_guest_access_active(self) -> bool:
        return (
            not self.direct_workspace_access
            and self.temporary_guest_access_until is not None
            and bool(self.session_secret_value)
            and datetime.now(UTC) < self.temporary_guest_access_until
        )

    @property
    def allowed_host_list(self) -> list[str]:
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]

    @model_validator(mode="after")
    def resolve_storage_paths(self) -> "Settings":
        if self.knowledge_semantic_enabled and self.knowledge_directory is None:
            raise ValueError("KNOWLEDGE_SEMANTIC_ENABLED requires KNOWLEDGE_DIRECTORY")
        root = self.persistence_root
        if root is None:
            return self
        if not root.is_absolute():
            raise ValueError("PERSISTENCE_ROOT must be an absolute local directory")
        for name in (
            "user_database_path",
            "knowledge_directory",
            "organizational_memory_path",
            "accepted_output_directory",
            "log_file_path",
        ):
            path = getattr(self, name)
            if path is not None and not path.is_absolute():
                if ".." in path.parts:
                    raise ValueError(f"{name} cannot traverse outside PERSISTENCE_ROOT")
                setattr(self, name, root / path)
        return self

    @model_validator(mode="after")
    def validate_deployment_safety(self) -> "Settings":
        scrape = self.metrics_token.get_secret_value()
        if scrape and (
            len(scrape) < 32
            or not scrape.isascii()
            or not scrape.isprintable()
            or " " in scrape
            or scrape == self.api_auth_token_value
        ):
            raise ValueError(
                "METRICS_TOKEN must be distinct and contain 32+ visible ASCII characters"
            )
        if self.max_upload_bytes >= self.max_request_body_bytes:
            raise ValueError("MAX_UPLOAD_BYTES must be smaller than MAX_REQUEST_BODY_BYTES")
        minimum_coordinator_budget = self.copilot_timeout_seconds * 4
        if self.copilot_coordinator_timeout_seconds < minimum_coordinator_budget:
            raise ValueError(
                "COPILOT_COORDINATOR_TIMEOUT_SECONDS must be at least four times "
                "COPILOT_TIMEOUT_SECONDS to cover both specialist routes and revisions"
            )
        if self.organizational_memory_enabled:
            from app.repositories.protected_memory import MemoryProtectionError, validate_key

            try:
                validate_key(self.organizational_memory_encryption_key.get_secret_value())
            except MemoryProtectionError as error:
                raise ValueError(
                    "Enabled organisational memory requires ORGANIZATIONAL_MEMORY_ENCRYPTION_KEY. "
                    "Supply a Fernet key through your secret manager, or disable memory."
                ) from error
        if self.is_production:
            token = self.api_auth_token_value
            if len(token) < 32:
                raise ValueError("API_AUTH_TOKEN must contain at least 32 characters in production")
            if not self.allowed_host_list or "*" in self.allowed_host_list:
                raise ValueError("ALLOWED_HOSTS must contain explicit hosts in production")
            if not self.json_logs:
                raise ValueError("JSON_LOGS must remain enabled in production")
            if bool(self.app_password_value) != bool(self.session_secret_value):
                raise ValueError(
                    "APP_PASSWORD and SESSION_SECRET must either both be configured "
                    "or both be empty"
                )
            if self.browser_login_enabled and (
                len(self.app_password_value) < 12 or len(self.session_secret_value) < 32
            ):
                raise ValueError(
                    "APP_PASSWORD must contain at least 12 characters and "
                    "SESSION_SECRET at least 32"
                )
        return self


@lru_cache
def _base_settings() -> Settings:
    return Settings()


def get_settings() -> Settings:
    from app.services.domain_profiles import effective_settings

    return effective_settings(_base_settings())
