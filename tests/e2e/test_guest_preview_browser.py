"""Guest UI must not request or link to protected workspace content."""

import os
from pathlib import Path
from urllib.parse import urlparse

import pytest

from app.core.roles import capabilities
from tests.e2e.test_mobile_navigation_browser import mobile_route


@pytest.mark.skipif(os.environ.get("RUN_BROWSER_TESTS") != "1", reason="Opt-in browser check")
@pytest.mark.parametrize("width", [390, 1440])
def test_guest_preview_hides_evidence_and_does_not_fetch_customer_data(width):
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": 900})
        api_paths = []
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def route(request):
            path = urlparse(request.request.url).path
            if path.startswith("/api/"):
                api_paths.append(path)
            if path == "/":
                html = (Path(__file__).parents[2] / "app/static/index.html").read_text()
                request.fulfill(
                    body=html.replace(
                        '<body data-access-pending="true">',
                        '<body data-access-pending="true" data-guest="true">',
                    ),
                    content_type="text/html",
                )
            elif path == "/api/auth/profile":
                request.fulfill(
                    json={
                        "is_guest": True,
                        "role": "guest",
                        "display_name": "Guest",
                        "initials": "G",
                        "capabilities": capabilities("guest"),
                    }
                )
            elif path in {"/api/appearance", "/api/domain-profiles/active"}:
                request.fulfill(status=403)
            elif path == "/api/workflow/guest-generation":
                assert request.request.method == "POST"
                assert "requirements.pdf" in request.request.post_data
                request.fulfill(
                    json={
                        "stories": [
                            {
                                "id": "ST-001",
                                "title": "Save a draft",
                                "narrative": "A user can save a draft.",
                                "acceptance_criteria": ["The saved draft can be reopened."],
                            }
                        ],
                        "test_cases": [
                            {
                                "story_id": "ST-001",
                                "title": "Reopen a saved draft",
                                "steps": [
                                    {
                                        "action": "Open the draft",
                                        "expected_result": "The draft loads",
                                    },
                                ],
                            }
                        ],
                    }
                )
            else:
                mobile_route(request)

        page.route("**/*", route)
        page.goto("http://localhost/")
        pw.expect(page.locator(".guest-banner")).to_contain_text("preview")
        pw.expect(page.locator('.primary-nav a[href="/progress"]')).to_be_hidden()
        pw.expect(page.locator('[data-workspace-page="/progress"]')).to_be_hidden()
        pw.expect(page.locator("#generate")).to_be_disabled()
        pw.expect(page.locator(".stage-tabs [role=tab]:visible strong")).to_have_text(
            ["Requirements", "Stories", "Test cases"]
        )
        page.get_by_role("tab", name="Test cases").click()
        pw.expect(page.locator(".topbar h1")).to_have_text("Test cases")
        pw.expect(page.locator("#stage-panel-4")).to_be_visible()
        pw.expect(page.locator("#stage-cases")).to_be_disabled()
        page.get_by_role("tab", name="Requirements").click()
        pw.expect(page.get_by_role("heading", name="Describe your task")).to_be_visible()
        overview = page.get_by_role("region", name="About AutoFinanceQuality")
        pw.expect(overview).to_be_visible()
        pw.expect(overview).to_contain_text("Automation and execution")
        pw.expect(overview).to_contain_text("5 stories and 10 manual test cases")
        page.get_by_role("button", name="Add requirements document").click()
        pw.expect(page.get_by_role("dialog", name="Add requirement source")).to_be_visible()
        pw.expect(page.get_by_role("button", name="Link Jira ticket")).to_be_hidden()
        page.locator("#requirement-file").set_input_files(
            {"name": "requirements.pdf", "mimeType": "application/pdf", "buffer": b"preview"}
        )
        pw.expect(page.locator("#file-preview")).to_contain_text("requirements.pdf")
        page.get_by_role("button", name="Run task").click()
        pw.expect(page.locator("#guest-stories")).to_contain_text("Save a draft")
        page.get_by_role("tab", name="Test cases").click()
        pw.expect(page.locator("#guest-cases")).to_contain_text("Expected result: The draft loads")
        assert not page.locator('a[href^="/api/automation/reports/"]:visible').count()
        page.wait_for_timeout(300)
        assert set(api_paths) <= {
            "/api/health",
            "/api/auth/profile",
            "/api/automation/languages",
            "/api/appearance",
            "/api/domain-profiles/active",
            "/api/workflow/guest-generation",
        }
        assert not errors
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
