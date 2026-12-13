"""Application use-case services and the functional test-design pipeline."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.agents import AgentRegistry, TestStorageAgent
from app.agents.lifecycle_agents import BusinessRulesAgent, KnowledgeAgent, TestDataAgent
from app.agents.requirements_validation import RequirementsValidationAgent
from app.core.observability import publish_lifecycle_event
from app.orchestration.agent_runtime import AgentEvent, AgentRuntime
from app.repositories import persistence
from app.repositories.memory import OrganizationalMemory
from app.schemas.models import (
    BusinessRule,
    ExpandRequest,
    GenerateRequest,
    GenerationSource,
    GenerationTarget,
    ManualTestingType,
    TestFormat,
    TestSuite,
)
from app.services.document_ingestion import ExtractedDocument, InputAgent

if TYPE_CHECKING:
    from app.agents.test_case_generator_agent import TestCaseGeneratorAgent
    from app.agents.test_case_validator import TestCaseValidatorAgent, ValidationReport

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PipelineResult:
    suite: TestSuite
    validation: ValidationReport
    document: ExtractedDocument | None = None
    trace: tuple[AgentEvent, ...] = ()
    source_request: GenerateRequest | None = None


class MultiAgentTestPipeline:
    """Input -> storage lookup -> generation -> validation -> validated storage."""

    def __init__(
        self,
        input_agent: InputAgent,
        generator: TestCaseGeneratorAgent,
        validator: TestCaseValidatorAgent,
        storage: TestStorageAgent,
        runtime: AgentRuntime | None = None,
        requirements_validator: RequirementsValidationAgent | None = None,
    ) -> None:
        self.input_agent = input_agent
        self.generator = generator
        self.validator = validator
        self.storage = storage
        self.business_rules = BusinessRulesAgent()
        self.knowledge = KnowledgeAgent(storage)
        self.test_data = TestDataAgent()
        self.runtime = runtime
        self.requirements_validator = requirements_validator or RequirementsValidationAgent()

    async def run(self, request: GenerateRequest) -> PipelineResult:
        from app.services.dashboard import suite_details

        dashboard = persistence.provider.dashboard(self.storage.memory.path)
        run_id = dashboard.start("test_generation")
        try:
            result = await self._run(request)
        except BaseException as error:
            dashboard.finish(
                run_id, "cancelled" if isinstance(error, asyncio.CancelledError) else "failed"
            )
            raise
        dashboard.finish(
            run_id,
            "completed" if result.validation.passed else "validation_failed",
            suite_details(result.suite, result.validation.passed),
        )
        return result

    async def _run(self, request: GenerateRequest) -> PipelineResult:
        request = self.business_rules.enrich(
            request, getattr(self.requirements_validator, "settings", None)
        )
        targeted = self.storage.memory.latest_targeted_review(request)
        request = self.storage.memory.with_reviews(request)
        await self.requirements_validator.require(request)
        publish_lifecycle_event(
            "Business Rules Agent",
            "enrich_requirements",
            "success",
            f"Prepared {len(request.business_rules)} explicit business rules for orchestration.",
        )
        known = self.knowledge.recall(request)
        if known is not None:
            publish_lifecycle_event(
                "Knowledge Agent",
                "recall_approved_suite",
                "success",
                f"Reused an exact approved suite containing {len(known.test_cases)} cases.",
            )
            logger.info(
                "memory_lookup result=hit memory_key=%s copilot_contacted=false cases=%s",
                known.memory_key,
                len(known.test_cases),
            )
            validation = self.validator.validate(request, known)
            trace = (
                AgentEvent(
                    sequence=1,
                    tool="lookup_memory",
                    status="success",
                    summary=(
                        f"Found {len(known.test_cases)} reusable cases locally; "
                        "Copilot was not contacted."
                    ),
                ),
            )
            return PipelineResult(known, validation, trace=trace)
        logger.info("memory_lookup result=miss copilot_contacted=true")
        publish_lifecycle_event(
            "Knowledge Agent",
            "recall_approved_suite",
            "miss",
            "No exact approved suite matched; new governed generation is required.",
        )
        if targeted is not None:
            previous, target_ids = targeted
            generation_request = request.model_copy(
                update={
                    "additional_context": request.additional_context + "\n\n"
                    "TARGETED REVIEW: Return only the following test cases with their exact IDs. "
                    "Apply review comments only to these cases. Do not add or rename IDs or change "
                    "execution modes. This scope overrides earlier requests for a complete suite.\n"
                    + json.dumps(
                        [
                            case.model_dump(mode="json")
                            for case in previous.test_cases
                            if case.id in target_ids
                        ]
                    ),
                }
            )
            revised = self.test_data.generate(
                await self.generator.generate_revision(generation_request)
            )
            replacements = {case.id: case for case in revised.test_cases if case.id in target_ids}
            if set(replacements) != target_ids or any(
                sum(case.id == target for case in revised.test_cases) != 1 for target in target_ids
            ):
                raise ValueError("Revision did not return each requested test ID exactly once.")
            if any(
                replacements[case.id].execution_mode != case.execution_mode
                for case in previous.test_cases
                if case.id in target_ids
            ):
                raise ValueError("Revision changed the requested test execution mode.")
            generated = previous.model_copy(
                update={
                    "test_cases": [replacements.get(case.id, case) for case in previous.test_cases],
                    "memory_key": None,
                    "generation_source": revised.generation_source,
                }
            )
            validation = self.validator.validate(request, generated)
            suite = self.knowledge.remember(request, generated) if validation.passed else generated
            return PipelineResult(suite, validation)
        if self.runtime is not None:
            outcome = await self.runtime.run(request)
            # The coordinator can finish after validation without calling its storage tool.
            # Persist at the pipeline boundary so successful generation is always reusable.
            suite = outcome.suite
            if (
                outcome.validation.passed
                and suite.generation_source != GenerationSource.ORGANIZATIONAL_MEMORY
            ):
                suite = self.knowledge.remember(request, suite)
            return PipelineResult(suite, outcome.validation, trace=tuple(outcome.trace))
        generated = self.test_data.generate(await self.generator.generate(request))
        validation = self.validator.validate(request, generated)
        suite = self.knowledge.remember(request, generated) if validation.passed else generated
        return PipelineResult(suite, validation)

    async def run_document(
        self,
        filename: str,
        content: bytes,
        additional_context: str = "",
        output_format: TestFormat = TestFormat.NORMAL,
        business_rules: list[BusinessRule] | None = None,
        manual_testing_type: ManualTestingType = ManualTestingType.API,
        generation_target: GenerationTarget = GenerationTarget.AUTO,
        llm_model: str = "organization-default",
        finance_product_id: str | None = None,
        finance_journey_ids: list[str] | None = None,
        finance_calculation: dict[str, object] | None = None,
    ) -> PipelineResult:
        document, request = self.input_agent.from_document(
            filename, content, additional_context, output_format
        )
        from app.services.uploaded_brd import issue_brd_receipt

        request = request.model_copy(
            update={
                "uploaded_brd_text": document.text,
                "uploaded_brd_receipt": issue_brd_receipt(
                    document.text, self.requirements_validator.settings
                ),
                "business_rules": business_rules or [],
                "manual_testing_type": manual_testing_type,
                "generation_target": generation_target,
                "llm_model": llm_model,
                "finance_product_id": finance_product_id,
                "finance_journey_ids": finance_journey_ids or [],
                "finance_calculation": finance_calculation,
            }
        )
        result = await self.run(request)
        return PipelineResult(result.suite, result.validation, document, result.trace, request)


class TestGenerationService:
    """Application boundary for test-design use cases."""

    def __init__(
        self,
        registry: AgentRegistry,
        memory: OrganizationalMemory,
        requirements_validator: RequirementsValidationAgent | None = None,
    ) -> None:
        from app.agents.test_case_generator_agent import TestCaseGeneratorAgent
        from app.agents.test_case_validator import TestCaseValidatorAgent

        self.registry = registry
        self.memory = memory
        self.requirements_validator = requirements_validator or RequirementsValidationAgent()
        validator = TestCaseValidatorAgent()
        knowledge_source = persistence.provider.outputs(memory)
        self.pipeline = MultiAgentTestPipeline(
            InputAgent(),
            TestCaseGeneratorAgent(registry, validator, knowledge_source),
            validator,
            TestStorageAgent(memory),
            requirements_validator=self.requirements_validator,
        )

    async def generate(self, request: GenerateRequest) -> TestSuite:
        return (await self.pipeline.run(request)).suite

    async def expand(self, expansion: ExpandRequest) -> TestSuite:
        from app.services.dashboard import suite_details

        await self.requirements_validator.require(expansion.request)
        dashboard = persistence.provider.dashboard(self.memory.path)
        run_id = dashboard.start("test_generation")
        try:
            suite = await self.registry.get_test_design_agent().generate(
                BusinessRulesAgent().enrich(
                    expansion.request, getattr(self.requirements_validator, "settings", None)
                ),
                phase="expand",
                existing_titles=expansion.existing_titles,
            )
        except BaseException as error:
            dashboard.finish(
                run_id, "cancelled" if isinstance(error, asyncio.CancelledError) else "failed"
            )
            raise
        dashboard.finish(run_id, "completed", suite_details(suite, False))
        return suite


class RequirementToTestCaseService:
    """Orchestrate normalized requirement-to-test conversion."""

    def __init__(
        self,
        registry: AgentRegistry,
        memory: OrganizationalMemory,
        requirements_validator: RequirementsValidationAgent | None = None,
    ) -> None:
        self.registry = registry
        self.memory = memory
        self.requirements_validator = requirements_validator or RequirementsValidationAgent()

    async def convert(self, request: GenerateRequest) -> TestSuite:
        request = BusinessRulesAgent().enrich(
            request, getattr(self.requirements_validator, "settings", None)
        )
        await self.requirements_validator.require(request)
        known_suite = self.memory.get(request)
        if known_suite is not None:
            return known_suite
        agent = self.registry.get_requirement_to_test_case_agent()
        generated = await agent.generate(request)
        return self.memory.put(request, generated)

    async def expand(self, expansion: ExpandRequest) -> TestSuite:
        await self.requirements_validator.require(expansion.request)
        agent = self.registry.get_requirement_to_test_case_agent()
        return await agent.generate(
            BusinessRulesAgent().enrich(
                expansion.request, getattr(self.requirements_validator, "settings", None)
            ),
            phase="expand",
            existing_titles=expansion.existing_titles,
        )


# Preserve former import paths for callers while maintaining one service source file.
for _legacy_module in (
    "multi_agent_pipeline",
    "requirement_to_test_cases",
    "test_generation",
):
    sys.modules[f"{__name__}.{_legacy_module}"] = sys.modules[__name__]


__all__ = [
    "MultiAgentTestPipeline",
    "PipelineResult",
    "RequirementToTestCaseService",
    "TestGenerationService",
]
