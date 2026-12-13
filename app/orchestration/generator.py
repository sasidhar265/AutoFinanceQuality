import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import httpx

from app.agents import AgentCapability, AgentDescriptor
from app.agents.agent_activity import await_agent_activity
from app.agents.agent_instructions import generation_agent_instructions, with_runtime_guardrails
from app.agents.runner import (
    CopilotAgentRunner,
    CopilotGenerationError,
    StructuredAgentDefinition,
    json_object,
)
from app.core.config import Settings
from app.core.model_policy import CODEX_MODEL, COPILOT_MODEL, COPILOT_ROUTES
from app.core.observability import publish_lifecycle_event
from app.schemas.models import (
    ExecutionMode,
    GenerateRequest,
    GenerationSource,
    GenerationTarget,
    LlmModel,
    TestCase,
    TestFormat,
    TestSuite,
)
from app.services.usage import codex_output, record_provider_usage
from app.utils.child_environment import provider_environment
from app.utils.subprocess_cleanup import stop_process_tree

logger = logging.getLogger(__name__)

TEST_SUITE_AGENT = StructuredAgentDefinition(
    output_model=TestSuite,
    timeout_error="GitHub Copilot generation timed out. Try again.",
    empty_error="GitHub Copilot did not return a test suite.",
    invalid_error="GitHub Copilot returned output that did not match the test-suite schema.",
)


def copilot_error_message(error: Exception) -> str:
    """Return actionable Copilot failures without leaking provider responses."""
    message = str(error).casefold()
    if "auth" in message or "401" in message or "credential" in message:
        return (
            "GitHub Copilot is not authenticated. Run 'copilot login' or configure "
            "COPILOT_GITHUB_TOKEN, then restart."
        )
    if "403" in message or "forbidden" in message or "policy" in message:
        return (
            "GitHub Copilot access was denied. Ask your organization administrator to enable "
            "the Copilot CLI policy for your account."
        )
    if "rate" in message or "429" in message or "premium request" in message:
        return "GitHub Copilot usage is temporarily limited or its premium requests are exhausted."
    return "GitHub Copilot generation failed. Check the server logs and Copilot CLI status."


def system_prompt(
    request: GenerateRequest,
    profile: str = "auto-finance-quotation",
    settings: Settings | None = None,
) -> str:
    """Load the complete behavioral policy from repository-owned Markdown."""
    from app.core.config import get_settings
    from app.services.knowledge_agents import published_context

    configuration = (settings or get_settings()).model_copy(update={"agent_profile": profile})
    return with_runtime_guardrails(
        generation_agent_instructions(request.generation_target.value, profile, configuration)
        + published_context(configuration, "test_cases", request.description)
    )


def _gherkin_from_case(case: TestCase) -> str:
    given = _concise(case.preconditions[0] if case.preconditions else "prerequisites are satisfied")
    when = _concise(case.steps[0].action)
    then = _concise(case.steps[-1].expected_result)
    return "\n".join(
        [f"Scenario: {case.title}", f"  Given {given}", f"  When {when}", f"  Then {then}"]
    )


def _concise(value: str, limit: int = 100) -> str:
    """Keep fallback Gherkin readable without changing structured test detail."""
    first_clause = re.split(r"[.;\n]", " ".join(value.split()), maxsplit=1)[0].strip()
    if len(first_clause) <= limit:
        return first_clause
    shortened = first_clause[: limit + 1].rsplit(" ", 1)[0].rstrip(",:")
    return shortened or first_clause[:limit]


def finalize_suite(suite: TestSuite, request: GenerateRequest) -> TestSuite:
    """Enforce quality guarantees on untrusted Copilot output."""
    expected_mode = {
        GenerationTarget.MANUAL: ExecutionMode.MANUAL,
        GenerationTarget.AUTOMATION: ExecutionMode.AUTOMATION,
    }.get(request.generation_target)
    unique_cases: list[TestCase] = []
    seen: set[tuple[str, str]] = set()
    for case in suite.test_cases:
        fingerprint = (case.title.casefold().strip(), case.objective.casefold().strip())
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        gherkin_text = case.gherkin.strip() if case.gherkin else ""
        execution_mode = expected_mode or case.execution_mode
        if execution_mode == ExecutionMode.AUTOMATION and request.output_format == TestFormat.BDD:
            if not gherkin_text.startswith(("Scenario:", "Scenario Outline:")):
                gherkin_text = _gherkin_from_case(case)
            gherkin: str | None = gherkin_text
        else:
            gherkin = None
        scenario_group = case.scenario_group.strip() or suite.feature_name
        unique_cases.append(
            case.model_copy(
                update={
                    "scenario_group": scenario_group,
                    "execution_mode": execution_mode,
                    "gherkin": gherkin,
                }
            )
        )
    unique_cases.sort(key=lambda case: case.scenario_group.casefold())
    return suite.model_copy(
        update={
            "output_format": request.output_format,
            "test_cases": unique_cases,
        }
    )


def user_prompt(
    request: GenerateRequest,
    phase: str = "initial",
    existing_titles: list[str] | None = None,
) -> str:
    envelope = {
        "phase": phase,
        "generation_target": request.generation_target.value,
        "manual_testing_type": request.manual_testing_type.value,
        "output_format": request.output_format.value,
        "existing_titles": existing_titles or [],
        "source_material": request.description,
        "additional_context": request.additional_context,
        "business_rules": [rule.model_dump(mode="json") for rule in request.business_rules],
    }
    schema = json.dumps(TestSuite.model_json_schema(), separators=(",", ":"))
    return "REQUEST ENVELOPE\n" + json.dumps(envelope) + "\n\nOUTPUT SCHEMA\n" + schema


class GeneratorProvider(Protocol):
    descriptor: AgentDescriptor

    async def generate(
        self,
        request: GenerateRequest,
        phase: str = "initial",
        existing_titles: list[str] | None = None,
    ) -> TestSuite: ...


class CopilotGenerator:
    """Generate test suites exclusively through the official GitHub Copilot SDK."""

    descriptor = AgentDescriptor(
        runtime_id="github-copilot",
        display_name="GitHub Copilot Test Designer",
        capabilities=frozenset(
            {
                AgentCapability.REQUIREMENT_TO_TEST_CASE,
                AgentCapability.TEST_DESIGN,
                AgentCapability.NORMAL_STEPS,
                AgentCapability.SPECFLOW_BDD,
                AgentCapability.STRUCTURED_OUTPUT,
            }
        ),
    )

    def __init__(
        self,
        settings: Settings,
        client_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.settings = settings
        self.client_factory = client_factory

    async def generate(
        self,
        request: GenerateRequest,
        phase: str = "initial",
        existing_titles: list[str] | None = None,
    ) -> TestSuite:
        if request.llm_model.value not in COPILOT_ROUTES:
            raise CopilotGenerationError("Copilot requires claude-haiku-4.5 by application policy.")
        runner = CopilotAgentRunner(self.settings, self.client_factory)
        suite = await runner.generate_structured(
            TEST_SUITE_AGENT,
            instructions=system_prompt(request, self.settings.agent_profile, self.settings),
            prompt=user_prompt(request, phase, existing_titles),
            normalize=_normalize_suite_payload,
        )
        return finalize_suite(suite, request)


class OpenAIGenerator:
    """Generate a schema-validated suite through the OpenAI Responses API."""

    descriptor = AgentDescriptor(
        runtime_id="openai-api",
        display_name="OpenAI API Test Designer",
        capabilities=CopilotGenerator.descriptor.capabilities,
    )

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def generate(
        self,
        request: GenerateRequest,
        phase: str = "initial",
        existing_titles: list[str] | None = None,
    ) -> TestSuite:
        api_key = self.settings.openai_api_key_value
        if not api_key:
            raise CopilotGenerationError(
                "OpenAI API is not configured. Add OPENAI_API_KEY to .env and restart."
            )
        body = {
            "model": self.settings.openai_model,
            "instructions": system_prompt(request, self.settings.agent_profile, self.settings),
            "input": user_prompt(request, phase, existing_titles),
            "store": False,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "test_suite",
                    "strict": False,
                    "schema": TestSuite.model_json_schema(),
                }
            },
        }
        try:
            async with httpx.AsyncClient(timeout=self.settings.openai_timeout_seconds) as client:
                response = await client.post(
                    f"{self.settings.openai_base_url.rstrip('/')}/responses",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json=body,
                )
                response.raise_for_status()
            payload = response.json()
            record_provider_usage(self.settings, "openai-api", payload)
            content = _openai_output_text(payload)
            suite = TestSuite.model_validate(
                _normalize_suite_payload(json.loads(json_object(content)))
            )
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            if status == 401:
                message = "OpenAI API rejected OPENAI_API_KEY. Check the Platform API key."
            elif status == 429:
                message = "OpenAI API quota or rate limit is exhausted."
            else:
                message = f"OpenAI API generation failed with HTTP {status}."
            raise CopilotGenerationError(message) from error
        except (httpx.HTTPError, json.JSONDecodeError, ValueError) as error:
            raise CopilotGenerationError(
                "OpenAI API did not return a valid test suite. Check the server logs."
            ) from error
        return finalize_suite(
            suite.model_copy(update={"generation_source": GenerationSource.OPENAI}), request
        )


class GeminiGenerator:
    """Generate and validate test suites through Google's Gemini REST API."""

    descriptor = AgentDescriptor(
        runtime_id="gemini-api",
        display_name="Gemini API Test Designer",
        capabilities=CopilotGenerator.descriptor.capabilities,
    )

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def generate(
        self,
        request: GenerateRequest,
        phase: str = "initial",
        existing_titles: list[str] | None = None,
    ) -> TestSuite:
        if not self.settings.gemini_api_key_value:
            raise CopilotGenerationError(
                "Gemini API is not configured. Add GEMINI_API_KEY to .env and restart."
            )
        body = {
            "systemInstruction": {
                "parts": [
                    {"text": system_prompt(request, self.settings.agent_profile, self.settings)}
                ]
            },
            "contents": [
                {"role": "user", "parts": [{"text": user_prompt(request, phase, existing_titles)}]}
            ],
            "generationConfig": {
                "responseFormat": {
                    "text": {
                        "mimeType": "application/json",
                        "schema": TestSuite.model_json_schema(),
                    }
                }
            },
        }
        try:
            async with httpx.AsyncClient(timeout=self.settings.gemini_timeout_seconds) as client:
                response = await client.post(
                    f"{self.settings.gemini_base_url.rstrip('/')}/models/"
                    f"{self.settings.gemini_model}:generateContent",
                    headers={"x-goog-api-key": self.settings.gemini_api_key_value},
                    json=body,
                )
                response.raise_for_status()
            payload = response.json()
            record_provider_usage(self.settings, "gemini-api", payload)
            candidate = payload["candidates"][0]
            if candidate.get("finishReason") != "STOP":
                raise ValueError("Gemini response was blocked or incomplete")
            content = "".join(
                part.get("text", "")
                for part in candidate["content"]["parts"]
                if not part.get("thought")
            )
            suite = TestSuite.model_validate(
                _normalize_suite_payload(json.loads(json_object(content)))
            )
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            message = (
                "Gemini API quota or rate limit is exhausted."
                if status == 429
                else f"Gemini API generation failed with HTTP {status}. "
                "Check GEMINI_API_KEY and model access."
            )
            raise CopilotGenerationError(message) from error
        except (
            httpx.HTTPError,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
        ) as error:
            raise CopilotGenerationError(
                "Gemini API did not return a valid, complete test suite."
            ) from error
        return finalize_suite(
            suite.model_copy(update={"generation_source": GenerationSource.GEMINI}), request
        )


class CodexGenerator:
    """Use the locally authenticated Codex CLI in non-interactive read-only mode."""

    descriptor = AgentDescriptor(
        runtime_id="codex-cli",
        display_name="Codex CLI Test Designer",
        capabilities=CopilotGenerator.descriptor.capabilities,
    )

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def generate(
        self,
        request: GenerateRequest,
        phase: str = "initial",
        existing_titles: list[str] | None = None,
    ) -> TestSuite:
        executable = shutil.which(self.settings.codex_executable)
        if executable is None:
            raise CopilotGenerationError(
                "Codex CLI is not installed or is not available on the server PATH."
            )
        prompt = (
            system_prompt(request, self.settings.agent_profile, self.settings)
            + "\n\n"
            + user_prompt(request, phase, existing_titles)
        )
        process = None
        try:
            with tempfile.TemporaryDirectory(prefix="reqforge-codex-") as directory:
                temp_path = Path(directory)
                schema_path = temp_path / "test-suite.schema.json"
                output_path = temp_path / "test-suite.json"
                schema_path.write_text(
                    json.dumps(_strict_json_schema(TestSuite.model_json_schema())),
                    encoding="utf-8",
                )
                command = [
                    executable,
                    "exec",
                    "--json",
                    "--ephemeral",
                    "--sandbox",
                    "read-only",
                    "--skip-git-repo-check",
                    "--output-schema",
                    str(schema_path),
                    "--output-last-message",
                    str(output_path),
                ]
                command.extend(["--model", CODEX_MODEL])
                command.append("-")
                process = await asyncio.create_subprocess_exec(
                    *command,
                    cwd=directory,
                    env=provider_environment("CODEX_HOME", "CODEX_API_KEY", "OPENAI_API_KEY"),
                    start_new_session=os.name == "posix",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(prompt.encode("utf-8")),
                    timeout=self.settings.codex_timeout_seconds,
                )
                fallback_output = codex_output(self.settings, stdout)
                if process.returncode != 0:
                    raise CopilotGenerationError(_codex_failure_message(stderr))
                content = (
                    output_path.read_text(encoding="utf-8")
                    if output_path.exists()
                    else fallback_output
                )
                suite = TestSuite.model_validate(
                    _normalize_suite_payload(json.loads(json_object(content)))
                )
        except TimeoutError as error:
            raise CopilotGenerationError(
                f"Codex CLI generation timed out after {self.settings.codex_timeout_seconds:g} "
                "seconds. For large inputs, split the requirements into smaller batches and retry."
            ) from error
        except (OSError, json.JSONDecodeError, ValueError) as error:
            raise CopilotGenerationError(
                "Codex CLI did not return a valid test suite. Check the server logs."
            ) from error
        finally:
            if process is not None:
                await stop_process_tree(process)
        return finalize_suite(
            suite.model_copy(update={"generation_source": GenerationSource.CODEX}), request
        )


class FallbackGenerator:
    """Route explicit selections or fail over Copilot -> OpenAI API -> Gemini API -> Codex CLI."""

    descriptor = AgentDescriptor(
        runtime_id="automatic-fallback",
        display_name="Resilient AI Test Designer",
        capabilities=CopilotGenerator.descriptor.capabilities,
    )

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.copilot = CopilotGenerator(settings)
        self.openai = OpenAIGenerator(settings)
        self.codex = CodexGenerator(settings)
        self.gemini = GeminiGenerator(settings)

    async def generate(
        self,
        request: GenerateRequest,
        phase: str = "initial",
        existing_titles: list[str] | None = None,
    ) -> TestSuite:
        if request.llm_model == LlmModel.OPENAI:
            return await self._generate_with_activity(self.openai, request, phase, existing_titles)
        if request.llm_model == LlmModel.GEMINI:
            return await self._generate_with_activity(self.gemini, request, phase, existing_titles)
        if request.llm_model == LlmModel.CODEX:
            return await self._generate_with_activity(self.codex, request, phase, existing_titles)
        if request.llm_model != LlmModel.AUTO_FALLBACK:
            return await self._generate_with_activity(self.copilot, request, phase, existing_titles)

        failures: list[str] = []
        routes: tuple[tuple[str, GeneratorProvider, LlmModel], ...] = (
            ("github-copilot", self.copilot, LlmModel.ORGANIZATION_DEFAULT),
            ("openai-api", self.openai, LlmModel.OPENAI),
            ("gemini-api", self.gemini, LlmModel.GEMINI),
            ("codex-cli", self.codex, LlmModel.CODEX),
        )
        for route, provider, selection in routes:
            try:
                selected = request.model_copy(update={"llm_model": selection})
                return await self._generate_with_activity(
                    provider, selected, phase, existing_titles
                )
            except Exception as error:
                failures.append(f"{route}: {error}")
                publish_lifecycle_event(
                    "AI Provider",
                    "provider_fallback",
                    "info",
                    f"{route} could not complete generation; checking the next configured route.",
                )
                logger.warning(
                    "generation_provider_fallback route=%s error_type=%s",
                    route,
                    type(error).__name__,
                )
        raise CopilotGenerationError(
            "All configured AI providers are unavailable. " + " | ".join(failures)
        )

    async def _generate_with_activity(
        self,
        provider: GeneratorProvider,
        request: GenerateRequest,
        phase: str,
        existing_titles: list[str] | None,
    ) -> TestSuite:
        models = {
            "github-copilot": COPILOT_MODEL,
            "openai-api": self.settings.openai_model,
            "gemini-api": self.settings.gemini_model,
            "codex-cli": CODEX_MODEL,
        }
        route = {
            LlmModel.OPENAI: "openai-api",
            LlmModel.GEMINI: "gemini-api",
            LlmModel.CODEX: "codex-cli",
        }.get(request.llm_model, "github-copilot")
        return await await_agent_activity(
            provider.generate(request, phase, existing_titles),
            f"{route} / {models.get(route, 'configured model')}",
            f"{request.generation_target.value} test cases ({phase})",
        )


def _openai_output_text(payload: dict[str, Any]) -> str:
    chunks: list[str] = []
    for item in payload.get("output", []):
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for content in item.get("content", []):
            if isinstance(content, dict) and content.get("type") == "output_text":
                chunks.append(str(content.get("text", "")))
    if not chunks:
        raise ValueError("OpenAI response contained no output text")
    return "\n".join(chunks)


def _strict_json_schema(value: Any) -> Any:
    """Convert Pydantic's schema to the closed object shape required by Codex."""
    if isinstance(value, list):
        return [_strict_json_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    schema = {key: _strict_json_schema(item) for key, item in value.items() if key != "default"}
    properties = schema.get("properties")
    if isinstance(properties, dict):
        schema["additionalProperties"] = False
        schema["required"] = list(properties)
    return schema


def _codex_failure_message(stderr: bytes) -> str:
    """Classify the provider error tail without scanning the echoed user prompt."""
    diagnostic = stderr.decode("utf-8", errors="replace")
    error_tail = diagnostic.rsplit("\nERROR:", 1)[-1].casefold()
    if "invalid_json_schema" in error_tail:
        return "Codex CLI rejected the test-suite schema. Check the server logs."
    if any(marker in error_tail for marker in ("usage limit", "quota", "rate limit", "429")):
        return "Codex account usage limit is exhausted."
    if any(marker in error_tail for marker in ("not authenticated", "login required", "401")):
        return "Codex CLI is not authenticated. Run 'codex login' and restart."
    return "Codex CLI generation failed. Check the server logs."


_KEY = re.compile(r"[^a-z0-9]+")


def _key(value: object) -> str:
    return _KEY.sub("", str(value).casefold())


def _aliases(value: dict[str, Any]) -> dict[str, Any]:
    return {_key(key): item for key, item in value.items()}


def _list(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in re.split(r"[,;\n]", str(value)) if item.strip()]


def _normalize_suite_payload(payload: Any) -> Any:
    """Normalize common QA presentation labels before strict Pydantic validation."""
    if isinstance(payload, list):
        payload = {"feature_name": "Generated API test suite", "test_cases": payload}
    if not isinstance(payload, dict):
        return payload
    top = _aliases(payload)
    raw_cases = top.get("testcases", top.get("tests", []))
    if not isinstance(raw_cases, list):
        return payload
    feature_name = top.get("featurename", top.get("feature", top.get("name", "API test suite")))
    normalized_cases = [
        _normalize_case(item, index) if isinstance(item, dict) else item
        for index, item in enumerate(raw_cases, 1)
    ]
    normalized = dict(payload)
    normalized["feature_name"] = feature_name
    normalized["test_cases"] = normalized_cases
    return normalized


def _normalize_case(case: dict[str, Any], index: int) -> dict[str, Any]:
    values = _aliases(case)
    title = values.get("title", values.get("scenario", f"Generated scenario {index}"))
    priority = str(values.get("priority", "P2")).upper()
    test_type = str(values.get("testtype", "")).strip()
    candidate = str(values.get("automationcandidate", values.get("executionmode", "automation")))
    automation = candidate.casefold() not in {"false", "no", "manual", "n"}
    mode = "automation" if automation else "manual"
    category = values.get("category")
    if _key(category) not in {"critical", "smoke", "sanity", "regression"}:
        category = {"P0": "critical", "P1": "smoke", "P2": "sanity"}.get(priority, "regression")
    requirements = values.get(
        "acceptancecriteriacovered", values.get("requirementid", values.get("requirementids"))
    )
    tags = _list(values.get("tags"))
    http_status = values.get("httpstatus", values.get("statuscode"))
    if http_status not in (None, ""):
        tags.append(f"http-status:{http_status}")
    if test_type:
        tags.append(f"test-type:{test_type}")
    expected = values.get("expectedresult")
    steps = _normalize_steps(values.get("steps", []), expected)
    normalized = dict(case)
    normalized.update(
        {
            "id": str(values.get("id", values.get("testcaseid", f"TC-{index:03d}"))),
            "scenario_group": str(
                values.get(
                    "scenariogroup",
                    values.get("businessscenario", values.get("feature", "General scenario")),
                )
            ),
            "title": str(title),
            "objective": str(values.get("objective", title)),
            "category": category,
            "priority": priority,
            "execution_mode": mode,
            "feasibility_reason": str(
                values.get(
                    "feasibilityreason",
                    "Deterministic API behavior suitable for automation"
                    if automation
                    else "Requires human-led evaluation",
                )
            ),
            "preconditions": _list(values.get("preconditions")),
            "steps": steps,
            "test_data": _normalize_test_data(values.get("testdata")),
            "tags": list(dict.fromkeys(tags)),
            "acceptance_criteria_covered": _list(requirements),
            "gherkin": values.get("gherkin"),
        }
    )
    return normalized


def _normalize_steps(value: Any, case_expected: Any) -> Any:
    if not isinstance(value, list):
        return value
    normalized: list[Any] = []
    for item in value:
        if not isinstance(item, dict):
            normalized.append(item)
            continue
        fields = _aliases(item)
        normalized.append(
            {
                "action": fields.get("action", fields.get("step", fields.get("description"))),
                "expected_result": fields.get(
                    "expectedresult", fields.get("result", case_expected)
                ),
            }
        )
    return normalized


def _normalize_test_data(value: Any) -> Any:
    if value in (None, ""):
        return []
    if isinstance(value, dict):
        return [
            {"name": str(name), "value": str(item), "purpose": "Generated scenario input"}
            for name, item in value.items()
        ]
    if isinstance(value, list):
        normalized = []
        for index, item in enumerate(value, 1):
            if isinstance(item, dict):
                fields = _aliases(item)
                normalized.append(
                    {
                        "name": str(fields.get("name", f"input-{index}")),
                        "value": str(fields.get("value", fields.get("data", ""))),
                        "purpose": str(fields.get("purpose", "Generated scenario input")),
                    }
                )
            else:
                normalized.append(
                    {
                        "name": f"input-{index}",
                        "value": str(item),
                        "purpose": "Generated scenario input",
                    }
                )
        return normalized
    return [{"name": "input", "value": str(value), "purpose": "Generated scenario input"}]


def create_generator(settings: Settings) -> GeneratorProvider:
    return FallbackGenerator(settings)


TestCaseGenerator = CopilotGenerator
