import json

import pytest

from app.core.config import Settings
from app.orchestration.generator import system_prompt
from app.repositories import persistence
from app.schemas.models import GenerateRequest
from app.schemas.models import TestDatum as Datum
from app.services import historical_knowledge as history
from app.services.knowledge_agents import (
    KnowledgeAgentError,
    KnowledgeDefinition,
    ReviewAction,
    check_source,
    published_context,
    published_fingerprint,
    published_reference_sources,
    store,
)
from tests.integration.test_accepted_outputs import acceptance_request


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        runtime_config_path=None,
        user_secrets_enabled=False,
        organizational_memory_enabled=False,
        knowledge_directory=tmp_path / "knowledge",
        accepted_output_directory=tmp_path / "accepted",
    )


def accepted(settings, selected="TC-002"):
    request = acceptance_request()
    request.suite.test_cases[1].test_data = [
        Datum(name="sample", value="example-value", purpose="fixture")
    ]
    if selected:
        request.selected_case_ids = [selected]
    persistence.provider.accepted(settings).accept(request)
    return next(history.candidates(settings))["reference"]


def reviewed(settings, definition):
    repository = store(settings)
    identifier = repository.draft(KnowledgeDefinition.model_validate(definition), "owner")["id"]
    repository.review(
        identifier,
        ReviewAction(
            revision=1, note="Checked against accepted evidence.", approve_reference_use=True
        ),
        "reviewer",
    )
    return identifier


def test_verified_subset_requires_separate_publication_and_withdraws(settings):
    before = published_fingerprint(settings)
    reference = accepted(settings)
    assert [c["case_id"] for c in history.candidates(settings)] == ["TC-002"]
    definition = history.preview(settings, reference, False, False)
    assert "TC-001" not in definition["knowledge"]
    assert "example-value" not in definition["knowledge"]
    assert "example-value" in history.preview(settings, reference, False, True)["knowledge"]
    assert "Scenario: Recover an account" in definition["knowledge"]
    identifier = reviewed(settings, definition)
    assert published_fingerprint(settings) == before
    assert not published_context(settings, "test_cases", "Recover an account")
    store(settings).publish(identifier, 1, "publisher")
    assert published_fingerprint(settings) != before
    request = GenerateRequest(description="Recover an account")
    assert reference in system_prompt(request, settings.agent_profile, settings)
    assert reference in published_context(settings, "scenarios", request.description)
    assert not published_context(settings, "business_analysis", request.description)
    assert (
        published_reference_sources(settings, "test_cases", request.description)[0]["authority"]
        == "reference_only"
    )
    store(settings).withdraw(identifier, 1, "publisher")
    assert reference not in system_prompt(request, settings.agent_profile, settings)
    assert published_fingerprint(settings) == before


@pytest.mark.parametrize("suffix", ["suite.json", "acceptance.json", "automation-tests.feature"])
def test_published_code_requires_intact_evidence(settings, suffix):
    reference = accepted(settings)
    definition = history.preview(settings, reference, True, False)
    definition["knowledge"] += "\nReference file: Recovery.cs\npublic class Recovery {}"
    identifier = reviewed(settings, definition)
    store(settings).publish(identifier, 1, "publisher")
    fingerprint = published_fingerprint(settings)
    assert "Recovery.cs" in published_context(settings, "automation", "Recover an account")
    assert not published_context(settings, "test_cases", "Recover an account")
    with pytest.raises(KnowledgeAgentError):
        check_source(settings, definition | {"stages": ["test_cases"]})
    other = settings.model_copy(update={"agent_profile": "other"})
    assert not list(history.candidates(other))
    assert not published_context(other, "automation", "Recover an account")
    path = next(settings.accepted_output_directory.glob("*-" + suffix))
    path.write_bytes(path.read_bytes() + b" ")
    assert not published_context(settings, "automation", "Recover an account")
    assert published_fingerprint(settings) != fingerprint
    with pytest.raises(KnowledgeAgentError):
        check_source(settings, definition)


def test_manual_scope_and_invalid_references(settings):
    reference = accepted(settings, "TC-001")
    assert "automation" not in history.preview(settings, reference, False, False)["stages"]
    with pytest.raises(ValueError):
        history.preview(settings, reference, True, False)
    for bad in ["accepted-v1:../../outside:abc:0", reference[:-1] + "1", reference + "0"]:
        with pytest.raises(ValueError):
            history.resolve(settings, bad)
    assert not list(history.candidates(settings.model_copy(update={"knowledge_directory": None})))


@pytest.mark.parametrize("selected,expected", [(None, 2), ("TC-001", 0)])
def test_legacy_requires_verifiable_suite(settings, selected, expected):
    accepted(settings, selected)
    path = next(settings.accepted_output_directory.glob("*-acceptance.json"))
    old = json.loads(path.read_text())
    del old["agent_profile"], old["selected_suite_sha256"]
    path.write_text(json.dumps(old))
    available = list(history.candidates(settings))
    assert len(available) == expected
    assert all(row["legacy"] for row in available)


@pytest.mark.asyncio
async def test_reqnroll_generation_receives_reviewed_example_as_reference(settings, monkeypatch):
    from app.agents.artifact_runner import ArtifactGenerationRunner
    from app.agents.reqnroll_step_definition_agent import (
        ReqnRollStepDefinitionAgent,
        StepDefinitionRequest,
    )
    from app.schemas.models import LlmModel

    reference = accepted(settings)
    definition = history.preview(settings, reference, True, False)
    definition["knowledge"] += "\nReference file: Recovery.cs\npublic class Recovery {}"
    identifier = reviewed(settings, definition)
    store(settings).publish(identifier, 1, "publisher")
    request = acceptance_request()
    generation = StepDefinitionRequest(
        suite=request.suite, validation=request.validation.model_dump(), llm_model=LlmModel.CODEX
    )
    captured = []

    class PromptCaptured(Exception):
        pass

    async def capture(self, contract, *, instructions, prompt, **kwargs):
        captured.append((instructions, prompt, kwargs["llm_model"]))
        raise PromptCaptured

    monkeypatch.setattr(ArtifactGenerationRunner, "generate_structured", capture)
    agent = ReqnRollStepDefinitionAgent(settings)
    with pytest.raises(PromptCaptured):
        await agent.generate(generation)
    instructions, prompt, model = captured[0]
    assert "Recovery.cs" in instructions and reference in instructions
    assert "TC-001" not in prompt and "TC-002" in prompt
    assert model == LlmModel.CODEX
    store(settings).withdraw(identifier, 1, "publisher")
    with pytest.raises(PromptCaptured):
        await agent.generate(generation)
    assert "Recovery.cs" not in captured[1][0]
