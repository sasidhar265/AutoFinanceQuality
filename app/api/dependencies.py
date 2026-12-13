from fastapi import Depends

from app.agents import AgentRegistry, TestStorageAgent
from app.agents.reqnroll_step_definition_agent import ReqnRollStepDefinitionAgent
from app.agents.requirements_validation import RequirementsValidationAgent
from app.agents.test_case_generator_agent import TestCaseGeneratorAgent
from app.agents.test_case_validator import TestCaseValidatorAgent
from app.core.config import Settings, get_settings
from app.orchestration.agent_runtime import AgentRuntime
from app.orchestration.generator import create_generator
from app.orchestration.pipeline import (
    MultiAgentTestPipeline,
    RequirementToTestCaseService,
    TestGenerationService,
)
from app.repositories import persistence
from app.services.document_ingestion import DocumentIngestionService, InputAgent


def get_agent_registry(settings: Settings = Depends(get_settings)) -> AgentRegistry:
    """Compose the governed Copilot, OpenAI API, and Codex fallback runtime."""
    return AgentRegistry(create_generator(settings))


def get_reqnroll_step_definition_agent(
    settings: Settings = Depends(get_settings),
) -> ReqnRollStepDefinitionAgent:
    return ReqnRollStepDefinitionAgent(settings)


def get_test_generation_service(
    registry: AgentRegistry = Depends(get_agent_registry),
    settings: Settings = Depends(get_settings),
) -> TestGenerationService:
    memory = persistence.provider.memory(settings)
    return TestGenerationService(registry, memory, RequirementsValidationAgent(settings))


def get_requirement_to_test_case_service(
    registry: AgentRegistry = Depends(get_agent_registry),
    settings: Settings = Depends(get_settings),
) -> RequirementToTestCaseService:
    memory = persistence.provider.memory(settings)
    return RequirementToTestCaseService(registry, memory, RequirementsValidationAgent(settings))


def get_multi_agent_pipeline(
    registry: AgentRegistry = Depends(get_agent_registry),
    settings: Settings = Depends(get_settings),
) -> MultiAgentTestPipeline:
    memory = persistence.provider.memory(settings)
    validator = TestCaseValidatorAgent()
    knowledge_source = persistence.provider.outputs(memory)
    generator = TestCaseGeneratorAgent(registry, validator, knowledge_source)
    storage = TestStorageAgent(memory)
    input_agent = InputAgent(DocumentIngestionService(max_file_bytes=settings.max_upload_bytes))
    runtime = (
        AgentRuntime(settings, generator, validator, storage)
        if settings.model_directed_runtime_enabled
        else None
    )
    return MultiAgentTestPipeline(
        input_agent, generator, validator, storage, runtime, RequirementsValidationAgent(settings)
    )
