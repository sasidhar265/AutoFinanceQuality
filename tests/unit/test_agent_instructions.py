import pytest

from app.agents.agent_instructions import (
    generation_agent_instructions,
    load_agent_instructions,
    load_profile_instructions,
    step_definition_agent_instructions,
)
from app.orchestration import agent_runtime, generator


@pytest.mark.parametrize(
    "agent_id",
    [
        "decision-agent",
        "orchestrator-agent",
        "manual-test-generator",
        "manual-testing-specialist",
        "automation-test-generator",
        "reqnroll-step-definition-generator",
        "quality-gate",
        "context-converter",
        "output",
    ],
)
def test_markdown_agent_instruction_body_is_loadable(agent_id: str) -> None:
    body = load_agent_instructions(agent_id)

    assert body.startswith("You are")
    assert "---" not in body


def test_reqnroll_generator_requires_reusable_http_client_api_scripts() -> None:
    body = load_agent_instructions("reqnroll-step-definition-generator")

    assert "HttpClient" in body
    assert "IHttpClientFactory" in body
    assert "typed API client" in body
    assert "do not introduce RestSharp" in body


def test_coordinator_workflow_is_loaded_from_markdown() -> None:
    body = load_agent_instructions("orchestrator-agent")

    assert "You are OrchestratorAgent" in body
    assert "input ingested\nfrom the UI" in body
    assert "Design the risk-based test scenarios first" in body
    assert "DecisionAgent" in body
    assert "Always check organizational memory first" in body
    assert "Store only a passing suite" in body


def test_python_modules_do_not_embed_agent_system_prompts() -> None:
    assert not hasattr(generator, "SYSTEM_PROMPT")
    assert not hasattr(agent_runtime, "AGENT_SYSTEM_PROMPT")


def test_markdown_defines_input_output_and_manual_bdd_formats() -> None:
    decision = load_agent_instructions("decision-agent")
    manual = load_agent_instructions("manual-test-generator")
    automation = load_agent_instructions("automation-test-generator")
    quality_gate = load_agent_instructions("quality-gate")

    assert "## Input contract" in decision
    assert "## Canonical output contract" in decision
    assert "scenario-to-test-case routing and transformation agent" in decision
    assert "requested `output_format`" in decision
    assert "There is no numeric scenario or test-case cap" in decision
    assert "all distinct test cases" in decision
    assert "## Manual test-case format" in manual
    assert '"gherkin": null' in manual
    assert "## Automation test-case and scenario format" in automation
    assert "Scenario Outline:" in automation
    assert "Every placeholder must have a matching Examples column" in automation
    assert "## Required validation checklist" in quality_gate


def test_manual_generation_includes_discipline_specialist_policy() -> None:
    instructions = generation_agent_instructions("manual")

    assert "Manual Testing Specialist Agent" in instructions
    assert "manual_testing_type" in instructions
    assert "For `database`" in instructions


@pytest.mark.parametrize(
    "agent_id",
    [
        "business-rules",
        "context-converter",
        "knowledge",
        "output",
        "execution",
        "bug-reporter",
        "metrics",
        "test-data",
        "autofinancequality-coordinator",
        "reqnroll-step-definition-generator",
    ],
)
def test_support_agent_markdown_has_structured_contract(agent_id: str) -> None:
    body = load_agent_instructions(agent_id)

    assert "## Inputs" in body
    assert "## Validations" in body
    assert "## Outputs" in body


def test_unknown_markdown_agent_is_rejected() -> None:
    with pytest.raises(KeyError, match="Unknown Markdown agent"):
        load_agent_instructions("unapproved-agent")


def test_project_profile_loads_common_and_agent_override() -> None:
    body = load_profile_instructions("autofinancequality", "automation-test-generator")

    assert "Quality Lifecycle Studio default project profile" in body
    assert "Quality Lifecycle Studio automation override" in body
    assert "SpecFlow" in body


def test_reqnroll_instructions_include_auto_finance_brd_profile() -> None:
    body = step_definition_agent_instructions("auto-finance-quotation")

    assert "ReqnRoll Step Definition Generator" in body
    assert "domain requirements source" in body
    assert "POST /api/v1/quotations" in body
    assert "all nineteen BRD business errors" in body
    assert "UK Quotation Services ReqnRoll policy" in body


@pytest.mark.parametrize("profile", ["../secret", "Team Name", "", "UPPERCASE"])
def test_unsafe_profile_names_are_rejected(profile: str) -> None:
    with pytest.raises(ValueError, match="Agent profile"):
        load_profile_instructions(profile)


def test_unknown_safe_profile_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unknown agent profile"):
        load_profile_instructions("missing-team")


def test_current_service_scope_is_not_replaced_by_default_quotation_profile():
    from app.agents.agent_instructions import generation_agent_instructions

    for body in (
        generation_agent_instructions("automation"),
        step_definition_agent_instructions(),
    ):
        assert "Current explicit\nrequirements take precedence" in body
        assert "Preserve supplied FR-* and BR-* identifiers" in body.replace("`", "")
        assert "as the sole" not in body
    assert "Do not insert a competing passed/failed Quality Gate verdict" in (
        generation_agent_instructions("automation")
    )


@pytest.mark.parametrize("target", ["manual", "automation"])
def test_finance_risk_evidence_reaches_generation(target):
    body = generation_agent_instructions(target, "auto-finance-quotation")
    assert "quotation-risk-and-evidence.md" in body
    assert "Part exchange and settlement" in body
    assert "independently approved golden quote" in body
    assert "not additional approved business requirements" in body


def test_finance_risk_evidence_reaches_framework_generation():
    body = step_definition_agent_instructions("auto-finance-quotation")
    assert "quotation-risk-and-evidence.md" in body
    assert "Do not coerce" in body or "do not coerce" in body
    assert "System.Net.Http.HttpClient" in body


def test_finance_risk_evidence_does_not_leak_into_other_profiles():
    body = load_profile_instructions("autofinancequality", "automation-test-generator")
    assert "quotation-risk-and-evidence.md" not in body


@pytest.mark.parametrize("target", ["manual", "automation", "auto", "both"])
def test_runtime_generation_includes_senior_testing_roles(target):
    instructions = generation_agent_instructions(target)
    assert "senior test analyst" in instructions
    assert "senior test automation engineer" in instructions
    assert "independent expected results" in instructions
    assert "System.Net.Http.HttpClient" in instructions


def test_pack_runtime_includes_senior_engineering_and_execution_contract():
    instructions = step_definition_agent_instructions()
    assert "senior test automation engineer" in instructions
    assert "free of if/else, switch and ternary expressions" in instructions
    assert "actual discovered/executed results" in instructions
    assert "senior test automation engineer" in load_agent_instructions("multi-language")


def test_domain_library_matches_prompt_sources_and_remains_reference_only() -> None:
    from app.agents.agent_instructions import profile_knowledge_sources

    sources = profile_knowledge_sources("auto-finance-quotation")
    instructions = load_profile_instructions("auto-finance-quotation")
    assert len(sources) >= 7
    for source in sources:
        assert source["authority"] == "reference_only"
        assert source["content"] in instructions
        assert source["path"].startswith(".github/agent-profiles/")
    lifecycle = next(s for s in sources if s["id"] == "auto-finance-lifecycle.md")
    assert "quotation scope remains unchanged" in lifecycle["content"]


@pytest.mark.parametrize("profile", ["../auto-finance-quotation", "/tmp", "unknown-profile"])
def test_domain_library_rejects_outside_or_unknown_profiles(profile: str) -> None:
    from app.agents.agent_instructions import profile_knowledge_sources

    with pytest.raises(ValueError):
        profile_knowledge_sources(profile)
