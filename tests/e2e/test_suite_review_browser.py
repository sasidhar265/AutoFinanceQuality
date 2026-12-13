"""RUN_BROWSER_TESTS=1 pytest tests/e2e/test_suite_review_browser.py -q"""

import mimetypes
import os
from pathlib import Path
from urllib.parse import urlparse

import pytest

from app.services.appearance import Appearance


@pytest.mark.skipif(os.environ.get("RUN_BROWSER_TESTS") != "1", reason="Opt-in browser check")
@pytest.mark.parametrize("mode", ["manual", "automation"])
def test_review_regeneration_preserves_source_and_handles_failure_and_cancel(mode):
    playwright = pytest.importorskip("playwright.sync_api")
    static = Path(__file__).parents[2] / "app/static"
    source = {
        "description": "Original requirement: users sign in securely",
        "generation_target": mode,
        "manual_testing_type": "api",
        "llm_model": "auto-fallback",
        "output_format": "bdd" if mode == "automation" else "normal",
        "business_rules": [],
    }
    suite = {
        "feature_name": "Account access",
        "assumptions": [],
        "coverage_notes": [],
        "generation_source": "copilot",
        "test_cases": [
            {
                "id": "TC-001",
                "title": "Valid login",
                "scenario_group": "Account access",
                "objective": "Verify sign in",
                "execution_mode": mode,
                "category": "smoke",
                "priority": "P1",
                "preconditions": [],
                "test_data": [],
                "feasibility_reason": "Observable response",
                "acceptance_criteria_covered": [],
                "steps": [{"action": "Sign in", "expected_result": "Access granted"}],
                "gherkin": (
                    "Scenario: Sign in\n Given an account\n"
                    " When signing in\n Then access is granted"
                )
                if mode == "automation"
                else None,
            }
        ],
    }
    suite["test_cases"].append(
        {
            **suite["test_cases"][0],
            "id": "TC-002",
            "title": "Account locked",
            "scenario_group": "Lockout",
        }
    )
    validation = {"passed": True, "score": 100}
    reviews, generations, pending, errors = [], [], [], []

    def route_request(route):
        path = urlparse(route.request.url).path
        if path == "/" or path.startswith("/static/"):
            file = static / (path.removeprefix("/static/") if path != "/" else "index.html")
            route.fulfill(body=file.read_bytes(), content_type=mimetypes.guess_type(file)[0])
        elif path == "/api/appearance":
            route.fulfill(json=Appearance().model_dump(mode="json"))
        elif path == "/api/auth/profile":
            from app.core.roles import capabilities

            route.fulfill(
                json={
                    "username": "reviewer",
                    "display_name": "Reviewer",
                    "role": "test_lead",
                    "is_admin": False,
                    "capabilities": capabilities("test_lead"),
                }
            )
        elif path == "/api/output/accept":
            route.fulfill(
                json={
                    "selected_case_ids": route.request.post_data_json["selected_case_ids"],
                    "output_directory": "review",
                    "artifacts": [],
                }
            )
        elif path == "/api/reviews":
            reviews.append(route.request.post_data_json)
            route.fulfill(json={"review_id": "saved-review", "status": "saved"})
        elif path == "/api/agent/run":
            generations.append(route.request.post_data_json)
            pending.append(route)
        elif path.endswith("/cancel"):
            route.fulfill(json={"cancelled": True})
        elif path == "/api/llm/models":
            route.fulfill(
                json={
                    "models": [
                        {"model": "auto-fallback", "display_name": "Automatic", "can_use": True}
                    ]
                }
            )
        else:
            route.fulfill(json={"events": []})

    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.route("**/*", route_request)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("http://localhost/")
        # The reviewed suite carries its own source, independent of the editor draft.
        page.locator("#description").fill("A different draft from the reviewed requirements")
        page.evaluate(
            """data => {
            reviewSourceRequest = data.source; validationReport = data.validation;
            render(data.suite);
        }""",
            {"source": source, "suite": suite, "validation": validation},
        )
        picker = page.locator("#stage-picker")
        playwright.expect(picker).to_be_visible()
        picker.select_option("stories")
        page.go_back()
        playwright.expect(picker).to_have_value("test-cases")
        page.locator("#stage-tab-4").click()
        page.locator("#case-search").fill("lockout")
        playwright.expect(page.locator("#case-selection-count")).to_contain_text("1 of 2 shown")
        page.locator("#accept-selected").click()
        playwright.expect(page.locator("#case-filter")).to_have_value("selected")
        playwright.expect(page.locator("#cases .case:visible")).to_have_count(2)
        page.locator("#case-search").fill("lockout")
        page.locator("#select-none").click()
        page.locator("#case-search").fill("no match")
        playwright.expect(page.locator("#case-no-match")).to_be_visible()
        page.locator("#clear-case-filter").click()
        playwright.expect(page.locator("#case-selection-count")).to_contain_text("1 selected")
        page.locator("#accepted-by").fill("Reviewer")
        page.locator("#accept-selected").click()
        playwright.expect(page.locator("#review-state")).to_have_text("1 of 2 approved")
        page.locator("#case-filter").select_option("pending")
        playwright.expect(page.locator("#cases .case:visible")).to_have_count(1)
        page.get_by_role("button", name="Review TC-002", exact=True).click()
        page.locator("#case-review-comments-1").fill("Keep this draft")
        page.locator("#clear-case-filter").click()
        playwright.expect(page.locator("#case-review-panel-0")).to_be_hidden()
        page.get_by_role("button", name="Review TC-001", exact=True).click()
        playwright.expect(page.locator("#case-review-panel-0")).to_be_visible()
        page.get_by_role("button", name="Review TC-001", exact=True).click()
        playwright.expect(page.locator("#case-review-panel-0")).to_be_hidden()
        page.get_by_role("button", name="Review TC-001", exact=True).click()
        comments = "add a precise expected rejection for an invalid password"
        page.locator("#case-review-comments-0").fill(comments)
        page.locator("#case-review-panel-0 .save-case-review").click()
        playwright.expect(page.locator("#case-review-status-0")).to_contain_text("Review saved")
        page.wait_for_function(
            "document.querySelector('#case-review-panel-0 .save-case-review')"
            ".textContent === 'Regenerating…'"
        )
        page.wait_for_timeout(100)
        assert reviews[0]["request"] == source
        assert reviews[0]["comments"] == comments
        assert reviews[0]["test_case_id"] == "TC-001"
        assert generations[0] == source
        assert reviews[0]["suite"]["test_cases"][0]["execution_mode"] == mode
        pending.pop().fulfill(status=503, json={"detail": "Provider offline"})
        playwright.expect(page.locator("#case-review-status-0")).to_contain_text(
            "Review saved to knowledge. Provider offline"
        )
        playwright.expect(page.locator("#case-review-comments-0")).to_have_value(comments)
        assert page.evaluate("suite.test_cases[0].title") == "Valid login"
        page.wait_for_function("activeGeneration === null")
        assert page.evaluate("generationOperation.status") == "Failed"
        playwright.expect(page.locator("#case-review-panel-0 .save-case-review")).to_have_text(
            "Retry regeneration"
        )
        page.locator("#case-review-panel-0 .save-case-review").click()
        playwright.expect(page.locator("#case-review-panel-0 .save-case-review")).to_have_text(
            "Regenerating…"
        )
        page.wait_for_timeout(100)
        assert len(reviews) == 1
        assert len(generations) == 2
        suite["test_cases"][0]["title"] = "Invalid password is rejected"
        pending.pop().fulfill(
            json={"suite": suite, "validation": validation, "source_request": source}
        )
        playwright.expect(page.locator("#case-review-status-0")).to_contain_text(
            "Updated 1 test cases"
        )
        playwright.expect(page.locator("#review-state")).to_have_text("Review required")
        playwright.expect(page.locator("#case-review-comments-0")).to_have_value("")
        playwright.expect(page.locator("#case-review-comments-1")).to_have_value("Keep this draft")
        playwright.expect(page.locator(".case-check").nth(1)).not_to_be_checked()
        assert page.evaluate("stepDefinitionArtifact === null")
        page.wait_for_function("activeGeneration === null")
        assert page.evaluate("generationOperation.status") == "Completed"
        page.evaluate("showGenerationOverlay('manual')")
        playwright.expect(page.locator("#generation-agent-label")).to_have_text("Completed")
        playwright.expect(page.locator("#generation-overlay .generation-progress")).to_be_hidden()
        playwright.expect(
            page.locator("#generation-overlay .generation-agent-pulse")
        ).to_be_hidden()
        playwright.expect(page.locator("#cancel-generation-overlay")).to_be_hidden()
        page.evaluate("hideGenerationOverlay()")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.reload()
        playwright.expect(page.locator("#case-review-comments-1")).to_have_value("Keep this draft")
        playwright.expect(page.locator(".case-check").nth(1)).not_to_be_checked()
        page.locator("#case-review-comments-0").fill("Also add the locked account condition")
        page.locator("#case-review-panel-0 .save-case-review").click()
        playwright.expect(page.locator("#case-review-panel-0 .save-case-review")).to_have_text(
            "Regenerating…"
        )
        page.locator("#cancel-generation-overlay").click()
        playwright.expect(page.locator("#case-review-status-0")).to_contain_text(
            "Review saved to knowledge. Regeneration cancelled."
        )
        assert page.evaluate("suite.test_cases[0].title") == "Invalid password is rejected"
        page.wait_for_function("activeGeneration === null")
        assert page.evaluate("generationOperation.status") == "Cancelled"
        page.locator("#stage-tab-1").click()
        page.locator("#description").fill("New requirements invalidate the previous review")
        assert page.evaluate("suite === null && reviewSourceRequest === null")
        assert not errors, errors
        browser.close()
