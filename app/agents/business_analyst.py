"""Source-grounded senior BA review, independent of business approval gates."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.agents import AgentKind, FunctionalAgentDescriptor
from app.agents.agent_instructions import (
    load_agent_instructions,
    load_profile_instructions,
    profile_knowledge_sources,
)
from app.agents.artifact_runner import ArtifactGenerationRunner
from app.agents.requirements_validation import BusinessBaseline, Evidence
from app.agents.runner import StructuredAgentDefinition
from app.core.config import Settings
from app.core.observability import publish_lifecycle_event
from app.schemas.models import GenerateRequest
from app.services.domain_knowledge import DomainScope, guide_knowledge_sources, scope_guide_sources
from app.services.domain_profiles import baseline_bytes
from app.services.finance_domain import ground_request, load_domain_pack
from app.services.uploaded_brd import verify_brd_receipt

AREAS = (
    "scope_and_objectives",
    "products_and_journeys",
    "business_rules_and_decisions",
    "financial_expectations",
    "data_and_integrations",
    "exceptions_and_controls",
    "acceptance_and_testability",
    "operations_and_non_functional",
)
GENERAL_AREAS = tuple(
    {
        "products_and_journeys": "actors_and_workflows",
        "financial_expectations": "outcomes_and_measurement",
    }.get(area, area)
    for area in AREAS
)


class ReviewModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BAArea(ReviewModel):
    area: Literal[
        "scope_and_objectives",
        "products_and_journeys",
        "business_rules_and_decisions",
        "financial_expectations",
        "actors_and_workflows",
        "outcomes_and_measurement",
        "data_and_integrations",
        "exceptions_and_controls",
        "acceptance_and_testability",
        "operations_and_non_functional",
    ]
    status: Literal["covered", "gap", "not_applicable"]
    reason: str = Field(min_length=10, max_length=2000)
    document_quote: str = Field(max_length=2000)


class BAFinding(ReviewModel):
    severity: Literal["blocker", "major", "minor", "info"]
    title: str = Field(min_length=3, max_length=200)
    reason: str = Field(min_length=10, max_length=3000)
    recommendation: str = Field(min_length=10, max_length=3000)
    document_quote: str = Field(max_length=2000)
    evidence: list[Evidence] = Field(max_length=20)


class BAAssessment(ReviewModel):
    outcome: Literal["ready_for_business_review", "needs_clarification", "blocked"]
    summary: str = Field(min_length=20, max_length=4000)
    objectives: list[str] = Field(max_length=30)
    scope: list[str] = Field(max_length=50)
    areas: list[BAArea] = Field(min_length=8, max_length=8)
    findings: list[BAFinding] = Field(max_length=100)
    open_questions: list[str] = Field(max_length=50)
    next_steps: list[str] = Field(max_length=30)
    domain_checks: list["BADomainCheck"] = Field(default_factory=list, max_length=30)


class BADomainCheck(ReviewModel):
    topic_id: str
    status: Literal["covered", "gap", "conflict", "not_applicable"]
    reason: str = Field(min_length=10, max_length=3000)
    recommendation: str = Field(min_length=10, max_length=3000)
    document_quote: str = Field(max_length=2000)
    evidence: list[Evidence] = Field(default_factory=list, max_length=20)
    gap_origin: Literal["brd", "domain_knowledge", "none"] = "none"


class BADomainValidation(ReviewModel):
    status: Literal["covered", "needs_clarification", "not_applicable", "not_reported"]
    topics_available: int
    topics_reviewed: int
    covered: int
    gaps: int
    brd_gaps: int = 0
    knowledge_gaps: int = 0
    conflicts: int
    not_applicable: int
    evidence_verified: bool
    authority: Literal["reference_only"] = "reference_only"
    alignment_percent: float | None = None
    alignment_assessable: int = 0
    alignment_unassessable: int = 0
    alignment_method: str = "Covered / assessable in-scope topics × 100; equal topic weights."


def alignment_metrics(checks: list[BADomainCheck]) -> dict[str, Any]:
    applicable = [c for c in checks if c.status != "not_applicable"]
    assessable = [
        c for c in applicable if not (c.status == "gap" and c.gap_origin == "domain_knowledge")
    ]
    covered = sum(c.status == "covered" for c in assessable)
    return {
        "alignment_percent": round(100 * covered / len(assessable), 1) if assessable else None,
        "alignment_assessable": len(assessable),
        "alignment_unassessable": len(applicable) - len(assessable),
    }


class BAReport(BAAssessment):
    assessed_at: str
    document_fingerprint: str
    knowledge_fingerprint: str
    knowledge_sources: list[dict[str, str]]
    knowledge_limitations: list[str]
    domain_validation: BADomainValidation
    domain_scope: DomainScope
    domain_profile: str = "auto-finance-quotation"
    business_approval: Literal["not_granted"] = "not_granted"
    regulatory_compliance: Literal["not_assessed"] = "not_assessed"


class BusinessAnalystAgent:
    descriptor = FunctionalAgentDescriptor(
        id="business-analyst",
        name="BA Agent",
        kind=AgentKind.VALIDATOR,
        purpose="Senior domain-aware business analysis of BRD scope, gaps and readiness.",
        runtime="configured-ai-providers-with-deterministic-evidence-gate",
        capabilities=("brd-review", "domain-analysis", "document-summary", "source-citations"),
        instruction_file=".github/agents/business-analyst.agent.md",
    )

    def __init__(self, settings: Settings):
        self.settings = settings
        self.runner = ArtifactGenerationRunner(settings)

    def knowledge(
        self,
        *,
        include_guide_units: bool = False,
        stage: str = "business_analysis",
        query: str = "",
    ) -> tuple[list[dict[str, str]], str, list[str]]:
        sources: list[dict[str, str]] = []
        limitations = []
        try:
            raw = baseline_bytes(self.settings)
            if len(raw) > 500_000:
                raise ValueError("Baseline too large")
            baseline = BusinessBaseline.model_validate_json(raw)
            today = datetime.now(UTC).date()
            sources.extend(
                {
                    "id": s.id,
                    "version": s.version,
                    "title": s.title,
                    "authority": "approved_business_source",
                    "owner": s.approved_by,
                    "content": s.content,
                }
                for s in baseline.sources
                if s.status == "approved"
                and s.effective_from <= today
                and (s.expires_on is None or s.expires_on >= today)
            )
        except (OSError, ValueError):
            limitations.append("The approved business baseline is unavailable or invalid.")
        if self.settings.auto_finance_domain_enabled:
            try:
                pack = load_domain_pack(self.settings.auto_finance_domain_path)
                sources.append(
                    {
                        "id": "DOMAIN-CATALOGUE",
                        "version": pack.version,
                        "title": "Auto-finance products and journeys",
                        "authority": "reference_only",
                        "owner": "Configured domain pack",
                        "content": json.dumps(
                            {
                                "market": pack.market,
                                "products": [p.model_dump() for p in pack.products],
                                "journeys": [j.model_dump() for j in pack.journeys],
                            }
                        ),
                    }
                )
                sources.extend(
                    {
                        "id": f"DOMAIN-RULE:{r.id}",
                        "version": r.version,
                        "title": r.id,
                        "authority": "approved_business_source",
                        "owner": r.owner,
                        "content": r.description + "\nSource: " + r.source,
                        "rule_scope": json.dumps(
                            {"products": r.product_ids, "journeys": r.journey_ids}
                        ),
                    }
                    for r in pack.rules
                    if r.status == "approved"
                )
            except (OSError, ValueError):
                limitations.append(
                    "The configured auto-finance domain pack is unavailable or invalid."
                )
        sources.append(
            {
                "id": "DOMAIN-PROFILE",
                "version": "workspace",
                "title": self.settings.agent_profile,
                "authority": "reference_only",
                "owner": "Workspace profile",
                "content": load_profile_instructions(
                    self.settings.agent_profile, settings=self.settings
                ),
            }
        )
        if self.settings.agent_profile == "auto-finance-quotation":
            try:
                sources.extend(guide_knowledge_sources(include_units=include_guide_units))
            except (OSError, ValueError):
                limitations.append(
                    "The UK finance guide reference topics are unavailable or invalid."
                )
        else:
            sources.extend(
                {
                    **source,
                    "id": f"DOMAIN-REVIEW:{source['id']}",
                    "version": hashlib.sha256(source["content"].encode()).hexdigest()[:12],
                    "owner": "Domain profile",
                }
                for source in profile_knowledge_sources(self.settings.agent_profile, self.settings)
                if source["id"].startswith("review-")
            )
        from app.services.knowledge_agents import published_reference_sources

        sources.extend(published_reference_sources(self.settings, stage, query))
        if not any(s["authority"] == "approved_business_source" for s in sources):
            limitations.append(
                "No effective approved business sources are available; "
                "domain references do not approve pricing or business rules."
            )
        return (
            sources,
            hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest(),
            limitations,
        )

    def review_knowledge(
        self, request: GenerateRequest
    ) -> tuple[list[dict[str, str]], str, list[str], DomainScope]:
        available, _, limitations = self.knowledge(
            include_guide_units=True, query=request.description
        )
        guide = [source for source in available if source["id"].startswith("UK-AUTO-FINANCE:")]
        if self.settings.agent_profile == "auto-finance-quotation":
            selected, scope = scope_guide_sources(request, guide)
        else:
            selected = []
            scope = {
                "product": "",
                "journeys": [],
                "vehicle_condition": "",
                "scope_status": "identified",
                "scope_basis": ["Use the functionality and boundaries stated in the BRD."],
                "included_topics": [
                    source["title"]
                    for source in available
                    if source["id"].startswith("DOMAIN-REVIEW:")
                ],
                "excluded_topics": [],
                "excluded_journeys": [],
            }
        sources = []
        for source in available:
            if source["id"].startswith("UK-AUTO-FINANCE:"):
                continue
            if self.settings.agent_profile == "auto-finance-quotation" and source["id"] in {
                "DOMAIN-PROFILE",
                "DOMAIN-CATALOGUE",
            }:
                continue
            rule_scope = json.loads(source.get("rule_scope", "{}"))
            if rule_scope.get("products") and not set(rule_scope["products"]) & set(
                scope["product"].split(", ")
            ):
                continue
            if rule_scope.get("journeys") and not set(rule_scope["journeys"]) & set(
                scope["journeys"]
            ):
                continue
            sources.append(source)
        sources.extend(selected)
        if scope["scope_status"] == "needs_clarification":
            limitations.append(
                "Clarify the BRD's product and functionality before assessing domain gaps."
            )
        fingerprint = hashlib.sha256(
            json.dumps({"sources": sources, "scope": scope}, sort_keys=True).encode()
        ).hexdigest()
        return sources, fingerprint, limitations, scope

    async def review(self, request: GenerateRequest) -> BAReport:
        if request.uploaded_brd_text or request.uploaded_brd_receipt:
            document = request.uploaded_brd_text or ""
            if (
                not request.uploaded_brd_receipt
                or document not in request.description
                or not verify_brd_receipt(document, request.uploaded_brd_receipt, self.settings)
            ):
                raise HTTPException(422, "BRD verification failed. Upload the document again.")
        publish_lifecycle_event(
            "BA Agent review", "ba_review_source", "success", "BRD source evidence checked."
        )
        if (
            request.finance_product_id
            or request.finance_journey_ids
            or request.finance_calculation is not None
        ):
            if not self.settings.auto_finance_domain_enabled:
                raise HTTPException(422, "Auto-finance domain context is disabled.")
            try:
                request = ground_request(
                    request, load_domain_pack(self.settings.auto_finance_domain_path)
                )
            except (OSError, ValueError) as error:
                raise HTTPException(
                    422, "Auto-finance domain context is unavailable or invalid."
                ) from error
        sources, fingerprint, limitations, review_scope = self.review_knowledge(request)
        if len({source["id"] for source in sources}) != len(sources):
            raise HTTPException(
                422, "Knowledge sources must have unique IDs for citation verification."
            )
        domain_topics = [
            source
            for source in sources
            if source["id"].startswith(("UK-AUTO-FINANCE:", "DOMAIN-REVIEW:"))
        ]
        auto_finance = self.settings.agent_profile == "auto-finance-quotation"
        review_areas = AREAS if auto_finance else GENERAL_AREAS
        prompt = json.dumps(
            {
                "brd": request.description,
                "candidate_business_rules": [r.model_dump() for r in request.business_rules],
                "additional_context": request.additional_context,
                "knowledge_sources": sources,
                "knowledge_limitations": limitations,
                "required_review_areas": review_areas,
                "required_domain_topics": [
                    {key: source[key] for key in ("id", "title", "authority", "path")}
                    for source in domain_topics
                ],
                "selected_domain_scope": review_scope,
                "scope_constraints": (
                    "Evaluate only functionality in scope. Cite the criterion that makes a "
                    "topic applicable. Ask for approved policy when expected behavior is missing."
                ),
            },
            ensure_ascii=False,
        )
        publish_lifecycle_event(
            "BA Agent review", "ba_review_knowledge", "success", "Domain knowledge prepared."
        )
        source_map = {s["id"]: s["content"] for s in sources}
        document = " ".join(request.description.split())

        def validate(assessment: BAAssessment) -> BAAssessment:
            if {a.area for a in assessment.areas} != set(review_areas):
                raise ValueError("Assess every review area exactly once.")
            for area in assessment.areas:
                if area.status == "covered" and not area.document_quote.strip():
                    raise ValueError("Covered areas require a verified BRD quotation.")
            items: list[BAArea | BAFinding] = [*assessment.areas, *assessment.findings]
            for item in items:
                if item.document_quote and " ".join(item.document_quote.split()) not in document:
                    raise ValueError("A BRD quotation could not be verified.")
            for finding in assessment.findings:
                for evidence in finding.evidence:
                    quote = " ".join(evidence.quote.split())
                    if (
                        len(quote) < 10
                        or evidence.source_id not in source_map
                        or quote not in " ".join(source_map[evidence.source_id].split())
                    ):
                        raise ValueError("A knowledge citation could not be verified.")
            required = {source["id"] for source in domain_topics}
            returned = [check.topic_id for check in assessment.domain_checks]
            if len(returned) != len(required) or set(returned) != required:
                raise ValueError("Assess every supplied domain topic exactly once.")
            for check in assessment.domain_checks:
                if check.status == "gap" and check.gap_origin == "none":
                    raise ValueError("Identify whether a gap is in the BRD or domain knowledge.")
                if (
                    review_scope["scope_status"] == "identified"
                    and check.status in {"covered", "gap", "conflict"}
                    and not check.document_quote.strip()
                ):
                    raise ValueError("Scoped domain checks require a BRD criterion quotation.")
                if check.status == "not_applicable" and (
                    check.topic_id == "UK-AUTO-FINANCE:products"
                    and review_scope["product"]
                    or check.topic_id == "UK-AUTO-FINANCE:journey"
                    and review_scope["journeys"]
                ):
                    raise ValueError("Selected product and journey topics must be assessed.")
                if check.status == "covered" and not check.document_quote.strip():
                    raise ValueError("Covered domain topics require a verified BRD quotation.")
                if check.document_quote and " ".join(check.document_quote.split()) not in document:
                    raise ValueError("A domain check BRD quotation could not be verified.")
                if check.status != "not_applicable" and not any(
                    evidence.source_id == check.topic_id for evidence in check.evidence
                ):
                    raise ValueError("Applicable domain checks require a citation to their topic.")
                for evidence in check.evidence:
                    quote = " ".join(evidence.quote.split())
                    if (
                        len(quote) < 10
                        or evidence.source_id not in source_map
                        or quote not in " ".join(source_map[evidence.source_id].split())
                    ):
                        raise ValueError("A domain knowledge citation could not be verified.")
            return assessment

        assessment = await self.runner.generate_structured(
            StructuredAgentDefinition(
                BAAssessment,
                "BA review timed out.",
                "No BA review returned.",
                "Invalid BA review returned.",
                knowledge_query=request.description,
            ),
            instructions=load_agent_instructions("business-analyst")
            + "\n\n"
            + load_profile_instructions(
                self.settings.agent_profile, "business-analyst", self.settings
            ),
            prompt=prompt,
            validate=validate,
            llm_model=request.llm_model,
        )
        publish_lifecycle_event(
            "BA Agent review", "ba_review_assessment", "success", "Domain assessment generated."
        )
        validate(assessment)
        if self.review_knowledge(request)[1] != fingerprint:
            raise HTTPException(
                409, "Domain knowledge changed during the review. Run BA review again."
            )
        if any(f.severity == "blocker" for f in assessment.findings):
            assessment.outcome = "blocked"
        elif (
            limitations
            or any(a.status == "gap" for a in assessment.areas)
            or any(f.severity == "major" for f in assessment.findings)
            or assessment.open_questions
            or any(c.status in {"gap", "conflict"} for c in assessment.domain_checks)
        ):
            if assessment.outcome == "ready_for_business_review":
                assessment.outcome = "needs_clarification"
        publish_lifecycle_event(
            "BA Agent review",
            "ba_review_evidence",
            "success",
            "Review evidence and outcome checked.",
        )
        publish_lifecycle_event(
            "BA Agent review",
            "validation_basis",
            "passed",
            f"Checked all {len(review_areas)} review areas, required BRD excerpts, "
            "BRD quotation grounding, and cited knowledge quotations against the loaded sources. "
            "Confirmed the knowledge fingerprint did not change during the review. "
            f"Review outcome: {assessment.outcome}. "
            "These are evidence checks, not business approval, "
            "regulatory assessment or test execution.",
        )
        publish_lifecycle_event(
            "BA Agent review",
            "validation_source",
            "info",
            "BRD in the current request; knowledge SHA-256 " + fingerprint + ".",
        )
        cited_ids = {e.source_id for finding in assessment.findings for e in finding.evidence}
        cited_ids.update(e.source_id for check in assessment.domain_checks for e in check.evidence)
        for source in sources:
            publish_lifecycle_event(
                "BA Agent review",
                "validation_source",
                "info",
                f"{source['title']} · {source['id']} · v{source['version']} · "
                f"{source['authority']} · "
                + (
                    "Cited quotation verified."
                    if source["id"] in cited_ids
                    else "Available to review; not cited in findings."
                ),
            )
        counts = {
            status: sum(check.status == status for check in assessment.domain_checks)
            for status in ("covered", "gap", "conflict", "not_applicable")
        }
        domain_validation = BADomainValidation(
            status="not_reported"
            if not domain_topics
            else "needs_clarification"
            if counts["gap"] or counts["conflict"]
            else "covered"
            if counts["covered"]
            else "not_applicable",
            topics_available=len(domain_topics),
            topics_reviewed=len(assessment.domain_checks),
            covered=counts["covered"],
            gaps=counts["gap"],
            brd_gaps=sum(
                c.status == "gap" and c.gap_origin == "brd" for c in assessment.domain_checks
            ),
            knowledge_gaps=sum(
                c.status == "gap" and c.gap_origin == "domain_knowledge"
                for c in assessment.domain_checks
            ),
            conflicts=counts["conflict"],
            not_applicable=counts["not_applicable"],
            evidence_verified=any(check.evidence for check in assessment.domain_checks),
            **alignment_metrics(assessment.domain_checks),
        )
        publish_lifecycle_event(
            "BA domain validation",
            "validation_basis",
            "failed"
            if domain_validation.status == "needs_clarification"
            else "passed"
            if domain_topics
            else "info",
            f"Reviewed {len(assessment.domain_checks)} domain topics: "
            f"{counts['covered']} covered, {counts['gap']} gaps, {counts['conflict']} conflicts, "
            f"{counts['not_applicable']} outside scope. "
            "Returned citations checked; reference guidance only.",
        )
        return BAReport(
            **assessment.model_dump(),
            assessed_at=datetime.now(UTC).isoformat(),
            document_fingerprint=hashlib.sha256(request.model_dump_json().encode()).hexdigest(),
            knowledge_fingerprint=fingerprint,
            knowledge_sources=[{k: v for k, v in s.items() if k != "content"} for s in sources],
            knowledge_limitations=limitations,
            domain_validation=domain_validation,
            domain_scope=review_scope,
            domain_profile=self.settings.agent_profile,
        )
