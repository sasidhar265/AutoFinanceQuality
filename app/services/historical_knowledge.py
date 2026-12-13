"""Build reviewable references from explicitly accepted, integrity-checked cases."""

import hashlib
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.schemas.models import AcceptanceReceipt, ExecutionMode, TestCase, TestSuite

PREFIX = "accepted-v1:"
_STEM = re.compile(r"[0-9]{8}T[0-9]{6,12}Z-[a-z0-9-]{1,60}")


def _read(path: Path, limit: int = 20_000_000) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Invalid acceptance file")
    return path.read_bytes()


def _snapshot(settings: Settings, stem: str) -> tuple[AcceptanceReceipt, TestSuite, str]:
    if settings.knowledge_directory is None or not _STEM.fullmatch(stem):
        raise ValueError("Invalid acceptance reference")
    root = settings.accepted_output_directory
    raw = _read(root / f"{stem}-acceptance.json", 1_000_000)
    receipt = AcceptanceReceipt.model_validate_json(raw)
    if receipt.agent_profile is not None and receipt.agent_profile != settings.agent_profile:
        raise ValueError("Different profile")
    payload = _read(root / f"{stem}-suite.json")
    suite = TestSuite.model_validate_json(payload)
    if receipt.selected_suite_sha256:
        valid = hashlib.sha256(payload).hexdigest() == receipt.selected_suite_sha256
    else:
        # Older receipts only bind the full suite. Partial selections cannot be reconstructed.
        valid = hashlib.sha256(suite.model_dump_json().encode()).hexdigest() == receipt.suite_hash
    ids = [case.id for case in suite.test_cases]
    if (
        not valid
        or not receipt.accepted_by.strip()
        or ids != receipt.selected_case_ids
        or len(ids) != len(set(ids))
        or not receipt.artifacts
    ):
        raise ValueError("Invalid selection")
    for artifact in receipt.artifacts:
        if Path(artifact.filename).name != artifact.filename or not artifact.filename.startswith(
            stem + "-"
        ):
            raise ValueError("Invalid artifact name")
        if hashlib.sha256(_read(root / artifact.filename)).hexdigest() != artifact.sha256:
            raise ValueError("Accepted artifact changed")
    return receipt, suite, PREFIX + stem + ":" + hashlib.sha256(raw).hexdigest()


def candidates(settings: Settings) -> Iterator[dict[str, Any]]:
    root = settings.accepted_output_directory
    for path in sorted(root.glob("*-acceptance.json"), reverse=True)[:500]:
        try:
            receipt, suite, key = _snapshot(settings, path.name.removesuffix("-acceptance.json"))
        except (ValueError, OSError):
            continue
        for index, case in enumerate(suite.test_cases):
            yield {
                "reference": f"{key}:{index}",
                "feature": suite.feature_name,
                "case_id": case.id,
                "title": case.title,
                "accepted_at": receipt.accepted_at,
                "legacy": receipt.agent_profile is None,
                "automation": case.execution_mode == ExecutionMode.AUTOMATION
                and bool(case.gherkin),
            }


def resolve(settings: Settings, reference: str) -> tuple[TestSuite, TestCase]:
    _, stem, _, position = reference.split(":")
    _, suite, key = _snapshot(settings, stem)
    index = int(position)
    if not 0 <= index < len(suite.test_cases) or reference != f"{key}:{index}":
        raise ValueError("Unknown accepted case")
    return suite, suite.test_cases[index]


def eligible(settings: Settings, definition: dict[str, Any]) -> bool:
    reference = definition["source_reference"]
    if not reference.startswith(PREFIX):
        return True
    if definition["profile"] != settings.agent_profile:
        return False
    try:
        _, case = resolve(settings, reference.removesuffix(":implementation"))
    except (OSError, ValueError):
        return False
    stages = {"scenarios", "test_cases"}
    if case.execution_mode == ExecutionMode.AUTOMATION and case.gherkin:
        stages.add("automation")
    if reference.endswith(":implementation") and definition["stages"] != ["automation"]:
        return False
    return set(definition["stages"]) <= stages


def preview(
    settings: Settings, reference: str, automation: bool, include_data: bool
) -> dict[str, Any]:
    suite, case = resolve(settings, reference)
    automated = case.execution_mode == ExecutionMode.AUTOMATION and bool(case.gherkin)
    if automation and not automated:
        raise ValueError("An accepted automation scenario is required")
    fields = {
        "id",
        "title",
        "objective",
        "scenario_group",
        "preconditions",
        "steps",
        "acceptance_criteria_covered",
        "gherkin",
        "execution_mode",
    }
    if include_data:
        fields.add("test_data")
    evidence = {"feature": suite.feature_name, "case": case.model_dump(mode="json", include=fields)}
    stages = ["scenarios", "test_cases"]
    if automated:
        stages.append("automation")
    return {
        "name": f"{case.id} · {case.title}"[:100],
        "domain": "Automation example" if automation else "Historical test",
        "profile": settings.agent_profile,
        "stages": ["automation"] if automation else stages,
        "source_reference": reference + (":implementation" if automation else ""),
        "purpose": f"Reuse reviewed coverage from {suite.feature_name} / {case.id}"[:1000],
        "instructions": (
            "Reuse relevant coverage and compatible implementations only. Map to current "
            "requirements and report gaps. Current approved inputs, contracts and standards "
            "take precedence. Historical examples do not establish business rules."
        ),
        "knowledge": json.dumps(evidence, ensure_ascii=False, indent=2),
    }
