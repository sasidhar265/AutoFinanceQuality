import base64
import io
import json
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest

from app.core.config import Settings
from app.schemas.models import GenerateRequest
from app.services.playwright_pack import RUNNERS, select_runner
from app.services.website_framework import build_website_framework, framework_target
from app.services.website_inspection import (
    WebsiteInspection,
    WebsiteInspectionError,
    WebsiteInspectionService,
    WebsitePage,
)


@pytest.mark.parametrize("runner", RUNNERS, ids=lambda r: r.language)
@pytest.mark.asyncio
async def test_playwright_pack_from_public_evidence(monkeypatch, runner):
    url = "https://example.com/java/"
    request = GenerateRequest(
        description=f"Generate a Playwright pack using {runner.label} for {url}"
    )
    inspected = WebsiteInspection(
        pages=[
            WebsitePage(
                url=url,
                title="Published content",
                headings=["Home"],
                controls=[{"tag": "input", "selector": 'input[name="search"]'}],
                links=[],
            )
        ],
        warnings=[],
        description="Observed website",
    )
    monkeypatch.setattr(WebsiteInspectionService, "inspect", AsyncMock(return_value=inspected))
    assert framework_target(request) == url
    result = await build_website_framework(request, url, Settings())
    assert result.language == runner.language
    assert result.automation_tool == "Playwright"
    assert result.execution_status == "not_run"
    assert result.scenario_counts == {"smoke": 1, "sanity": 1, "regression": 2}
    assert result.page_objects == [f"Pages/WebsitePage.{runner.extension}"]
    with ZipFile(io.BytesIO(base64.b64decode(result.archive_base64))) as archive:
        assert runner.entry in archive.namelist()
        assert all(s.command in archive.read("README.md").decode() for s in result.test_suites)
        assert all(s.feature_file in archive.namelist() for s in result.test_suites)
        cases = json.loads(archive.read("Input/CaseData.Json"))
        assert all(c["url"] == url for c in cases)
        assert (
            next(c for c in cases if c["kind"] == "control")["selector"] == 'input[name="search"]'
        )
        assert all("Selenium" not in f.content for f in result.files)
        assert "Published content" not in archive.read(runner.entry).decode()


@pytest.mark.parametrize("stack", ["Java and C#", "Python", "Selenium Java", ""])
def test_playwright_requires_one_supported_language(stack):
    with pytest.raises(WebsiteInspectionError, match="one language"):
        select_runner(f"Generate Playwright {stack} for https://example.com/javascript")
