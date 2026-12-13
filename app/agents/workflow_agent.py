"""Markdown-directed story and scenario agents with validated stage handoffs."""

import json

from app.agents import AgentKind, FunctionalAgentDescriptor
from app.agents.agent_instructions import load_agent_instructions, profile_knowledge_sources
from app.agents.artifact_runner import ArtifactGenerationRunner
from app.agents.business_analyst import BusinessAnalystAgent
from app.agents.requirements_validation import RequirementsValidationAgent
from app.agents.runner import StructuredAgentDefinition
from app.agents.validation_evidence import fingerprint, functionality, labels
from app.agents.workflow_knowledge_agent import WorkflowKnowledgeAgent
from app.core.config import Settings
from app.core.observability import publish_lifecycle_event
from app.schemas.models import GenerateRequest
from app.schemas.workflow_models import (
    Scenario,
    ScenarioHandoff,
    Scenarios,
    Stories,
    StoryHandoff,
    TestPlanDraft,
    TestPlanRequest,
    TestPlanResult,
)


class WorkflowAgent:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.runner = ArtifactGenerationRunner(settings)
        self.knowledge = WorkflowKnowledgeAgent(settings)
        self.business_analyst = BusinessAnalystAgent(settings)
        self.requirements_validator = RequirementsValidationAgent(settings)

    async def test_plan(self, handoff: TestPlanRequest) -> TestPlanResult:
        from app.services.workspace_policy import apply_rules

        request = apply_rules(handoff.request, self.settings)
        sources, _, limitations = self.business_analyst.knowledge(
            stage="test_cases", query=request.description
        )
        sources.extend(
            {**source, "authority": "reference_only"}
            for source in profile_knowledge_sources(self.settings.agent_profile, self.settings)
            if not source["id"].startswith("review-")
        )
        publish_lifecycle_event(
            "Knowledge Agent",
            "prepare_test_plan_knowledge",
            "success",
            f"Prepared {len(sources)} workspace knowledge sources for test planning.",
        )
        result = await self.runner.generate_structured(
            StructuredAgentDefinition(
                TestPlanDraft,
                "Test planning timed out.",
                "No test plan was returned.",
                "The generated test plan was invalid.",
            ),
            instructions=load_agent_instructions("test-planning"),
            llm_model=request.llm_model,
            prompt=json.dumps(
                {
                    "requirements": request.model_dump(
                        mode="json", exclude={"uploaded_brd_receipt"}
                    ),
                    "reviewed_stories": handoff.stories.model_dump() if handoff.stories else None,
                    "knowledge_sources": sources,
                    "knowledge_limitations": limitations,
                    "output_schema": TestPlanDraft.model_json_schema(),
                }
            ),
        )
        return TestPlanResult(
            **result.model_dump(),
            knowledge_sources=[source["id"] for source in sources],
            knowledge_limitations=limitations,
        )

    async def stories(self, request: GenerateRequest) -> Stories:
        from app.services.workspace_policy import apply_rules

        request = apply_rules(request, self.settings)
        await self.requirements_validator.require(request)

        def validate(result: Stories) -> Stories:
            try:
                StoryHandoff(request=request, stories=result)
            except ValueError:
                self._story_evidence(request, result, passed=False)
                raise
            self._story_evidence(request, result, passed=True)
            return result

        sources, knowledge_fingerprint, limitations = self.business_analyst.knowledge(
            stage="stories", query=request.description
        )
        publish_lifecycle_event(
            "Knowledge Agent",
            "prepare_story_knowledge",
            "success",
            f"Prepared {len(sources)} domain/business reference sources for story generation. "
            f"{len(limitations)} knowledge limitations are recorded.",
        )
        key = self.knowledge.key(f"stories:{knowledge_fingerprint}", request)
        publish_lifecycle_event(
            "Knowledge Agent",
            "lookup_workflow",
            "running",
            "Checking whether a validated story batch can be reused.",
        )
        known = self.knowledge.recall(key, Stories, validate)
        if known is not None:
            return known
        publish_lifecycle_event(
            "Story Agent",
            "design_stories",
            "running",
            "No reusable story batch returned. Preparing requirements, "
            "domain context and output schema for AI generation.",
        )
        result = await self.runner.generate_structured(
            StructuredAgentDefinition(
                Stories,
                "Story generation timed out.",
                "No stories returned.",
                "Story generation returned invalid output.",
                knowledge_query=request.description,
            ),
            instructions=load_agent_instructions("story-generator"),
            llm_model=request.llm_model,
            prompt=request.model_dump_json()
            + "\nBUSINESS ANALYSIS KNOWLEDGE\n"
            + json.dumps({"sources": sources, "limitations": limitations})
            + "\nOUTPUT SCHEMA\n"
            + str(Stories.model_json_schema()),
            validate=validate,
        )
        self.knowledge.remember(key, validate(result))
        return result

    async def scenarios(self, handoff: StoryHandoff) -> Scenarios:
        from app.services.workspace_policy import apply_rules

        handoff = handoff.model_copy(
            update={"request": apply_rules(handoff.request, self.settings)}
        )
        await self.requirements_validator.require(
            handoff.request.model_copy(
                update={
                    "additional_context": handoff.request.additional_context
                    + "\n"
                    + handoff.stories.model_dump_json()
                }
            )
        )

        def validate(result: Scenarios) -> Scenarios:
            try:
                ScenarioHandoff(request=handoff.request, stories=handoff.stories, scenarios=result)
            except ValueError:
                self._scenario_evidence(handoff, result, passed=False)
                raise
            self._scenario_evidence(handoff, result, passed=True)
            return result

        source = StoryHandoff(request=handoff.request, stories=handoff.stories)
        key = self.knowledge.key("scenarios", source)
        publish_lifecycle_event(
            "Knowledge Agent",
            "lookup_workflow",
            "running",
            "Checking whether a validated scenario batch can be reused.",
        )
        known = self.knowledge.recall(key, Scenarios, validate)
        if known is not None:
            return known
        publish_lifecycle_event(
            "Scenario Agent",
            "design_scenarios",
            "running",
            "Preparing reviewed stories and acceptance criteria for scenario coverage design.",
        )
        result = await self.runner.generate_structured(
            StructuredAgentDefinition(
                Scenarios,
                "Scenario generation timed out.",
                "No scenarios returned.",
                "Scenario generation returned invalid output.",
                knowledge_query=handoff.request.description,
            ),
            instructions=load_agent_instructions("scenario-generator"),
            llm_model=handoff.request.llm_model,
            prompt=handoff.model_dump_json()
            + "\nOUTPUT SCHEMA\n"
            + str(Scenarios.model_json_schema()),
            validate=validate,
        )
        self.knowledge.remember(key, validate(result))
        return result

    @staticmethod
    def _story_evidence(request: GenerateRequest, stories: Stories, *, passed: bool) -> None:
        outcome = "passed" if passed else "failed"
        publish_lifecycle_event(
            "Story Agent",
            "validation_basis",
            outcome,
            functionality(request) + f" Story grounding {outcome} for {len(stories.stories)} "
            f"stories and {sum(len(s.acceptance_criteria) for s in stories.stories)} criteria. "
            "Checked unique story IDs and exact source excerpts against this requirement text. "
            f"Open questions: {len(stories.open_questions)}. "
            "This check does not establish complete requirements coverage or business approval.",
        )
        publish_lifecycle_event(
            "Story Agent",
            "validation_source",
            "info",
            f"Requirement text in request {fingerprint(request)}; stories {fingerprint(stories)}. "
            "Artifacts: " + labels([f"{s.id}: {s.title}" for s in stories.stories]) + ". "
            "Validation rules: StoryHandoff source grounding and unique IDs.",
        )

    @staticmethod
    def _scenario_evidence(handoff: StoryHandoff, scenarios: Scenarios, *, passed: bool) -> None:
        outcome = "passed" if passed else "failed"
        publish_lifecycle_event(
            "Scenario Agent",
            "validation_basis",
            outcome,
            functionality(handoff.request) + f" Scenario traceability {outcome} for "
            f"{len(scenarios.scenarios)} scenarios across {len(handoff.stories.stories)} stories. "
            "Checked unique scenario IDs, known story ownership, criteria drawn from the owning "
            "story, and coverage of every story and its acceptance criteria. "
            f"Open questions: {len(scenarios.open_questions)}. This is a design check.",
        )
        publish_lifecycle_event(
            "Scenario Agent",
            "validation_source",
            "info",
            f"Reviewed stories {fingerprint(handoff.stories)} from request "
            f"{fingerprint(handoff.request)}. "
            "Stories: " + labels([f"{s.id}: {s.title}" for s in handoff.stories.stories]) + ". "
            "Scenario ownership: "
            + labels([f"{s.id} → {s.story_id}: {s.title}" for s in scenarios.scenarios])
            + ". "
            "Validation rules: StoryHandoff and ScenarioHandoff traceability.",
        )


def _test_case_context(handoff: ScenarioHandoff) -> str:
    stories = handoff.stories.model_dump(mode="json")
    scenarios = handoff.scenarios.model_dump(mode="json")
    for payload in (stories, scenarios):
        payload.pop("generation_source", None)
        payload.pop("memory_key", None)
    return "\n\n".join(
        [
            handoff.request.additional_context,
            load_agent_instructions("workflow-test-cases"),
            json.dumps(stories),
            json.dumps(scenarios),
        ]
    )


def test_case_request(handoff: ScenarioHandoff) -> GenerateRequest:
    return GenerateRequest(
        **{**handoff.request.model_dump(), "additional_context": _test_case_context(handoff)}
    )


def select_test_scenarios(handoff: ScenarioHandoff, scenarios: list[Scenario]) -> ScenarioHandoff:
    criteria_by_story: dict[str, set[str]] = {}
    for scenario in scenarios:
        criteria_by_story.setdefault(scenario.story_id, set()).update(scenario.acceptance_criteria)
    stories = [
        story.model_copy(
            update={
                "acceptance_criteria": [
                    criterion
                    for criterion in story.acceptance_criteria
                    if criterion in criteria_by_story[story.id]
                ]
            }
        )
        for story in handoff.stories.stories
        if story.id in criteria_by_story
    ]
    return ScenarioHandoff(
        request=handoff.request,
        stories=handoff.stories.model_copy(update={"stories": stories}),
        scenarios=handoff.scenarios.model_copy(update={"scenarios": scenarios}),
    )


def test_case_batches(
    handoff: ScenarioHandoff, *, max_scenarios: int | None = None
) -> list[ScenarioHandoff]:
    """Split oversized handoffs without dropping scenario content or traceability."""
    if (max_scenarios is None or len(handoff.scenarios.scenarios) <= max_scenarios) and (
        len(_test_case_context(handoff)) <= 100_000
    ):
        return [handoff]

    batches: list[ScenarioHandoff] = []
    start = 0
    scenarios = handoff.scenarios.scenarios
    while start < len(scenarios):
        stop = min(start + (max_scenarios or 20), len(scenarios))
        while True:
            batch = select_test_scenarios(handoff, scenarios[start:stop])
            if len(_test_case_context(batch)) <= 100_000:
                batches.append(batch)
                break
            if stop == start + 1:
                raise ValueError(
                    f"Scenario {scenarios[start].id} and its source context exceed the "
                    "generation limit even when processed alone."
                )
            stop = start + (stop - start) // 2
        start = stop
    return batches


STORY_AGENT = FunctionalAgentDescriptor(
    id="story-generator-agent",
    name="Story Agent",
    kind=AgentKind.STORY_GENERATOR,
    purpose="Create source-grounded user stories as a senior auto-finance business analyst.",
    runtime="configured-ai-providers",
    capabilities=("requirements-to-stories", "source-traceability", "business-analysis"),
    instruction_file=".github/agents/story-generator.agent.md",
)
SCENARIO_AGENT = FunctionalAgentDescriptor(
    id="scenario-generator-agent",
    name="Scenario Agent",
    kind=AgentKind.SCENARIO_GENERATOR,
    purpose="Design format-neutral scenario coverage for reviewed story acceptance criteria.",
    runtime="configured-ai-providers",
    capabilities=("stories-to-scenarios", "story-traceability"),
    instruction_file=".github/agents/scenario-generator.agent.md",
)
