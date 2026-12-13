"""Exercise workflow stages and handoffs using deterministic provider responses."""

import copy
import json
import mimetypes
import os
from pathlib import Path
from urllib.parse import urlparse

import pytest

from app.core.roles import capabilities
from app.services.appearance import Appearance


@pytest.mark.skipif(os.environ.get("RUN_BROWSER_TESTS") != "1", reason="Opt-in browser check")
@pytest.mark.parametrize("mode", ["manual", "automation", "non_functional"])
def test_workflow_stage_handoffs_and_source_invalidation(mode):
    pw = pytest.importorskip("playwright.sync_api")
    static = Path(__file__).parents[2] / "app/static"
    fixture = json.loads(Path("automation/frameworks/repository/Input/Workflow.Json").read_text())
    handoff = fixture["approved-scenarios"]["body"]
    if mode == "automation":
        second_story = copy.deepcopy(handoff["stories"]["stories"][0])
        second_story["id"] = "ST-002"
        handoff["stories"]["stories"].append(second_story)
        second_scenario = copy.deepcopy(handoff["scenarios"]["scenarios"][0])
        second_scenario.update(id="SC-002", story_id="ST-002")
        handoff["scenarios"]["scenarios"].append(second_scenario)
    from tests.integration.test_automation_execution_agent import automation_suite

    suite = automation_suite().model_dump(mode="json")
    suite["test_cases"][0]["acceptance_criteria_covered"] = ["ST-001", "SC-001"]
    if mode != "automation":
        suite["test_cases"][0]["execution_mode"] = "manual"
        suite["test_cases"][0]["gherkin"] = None
    errors, calls, pending_stories, cancellations = [], [], [], []
    pending_stages = {}
    saved_cycle = {
        "id": "regression",
        "name": "Health regression",
        "build": "build-1",
        "environment": "QA",
    }
    completion_requests = []
    provider = "openai" if mode == "automation" else "codex"

    def route(r):
        path = urlparse(r.request.url).path
        if path in {"/", "/products", "/progress", "/auto-finance-guide"} or path.startswith(
            "/static/"
        ):
            file = static / (
                "index.html"
                if path in {"/", "/products", "/progress", "/auto-finance-guide"}
                else path.removeprefix("/static/")
            )
            r.fulfill(body=file.read_bytes(), content_type=mimetypes.guess_type(file)[0])
            return
        result = {"ok": True, "events": [], "complete": True, "models": []}
        if path == "/api/llm/models":
            result = {
                "models": [
                    {
                        "model": provider,
                        "display_name": provider,
                        "can_use": True,
                        "reason": "Test route",
                    }
                ]
            }
        elif path == "/api/appearance":
            result = Appearance().model_dump(mode="json")
        elif path == "/api/workspace/rules":
            result = {"business_rules": []}
        elif path == "/api/auth/profile":
            result = {
                "username": "reviewer",
                "display_name": "Reviewer",
                "role": "test_lead",
                "is_admin": False,
                "capabilities": capabilities("test_lead"),
            }
        elif path == "/api/stlc":
            result = {"cycles": [saved_cycle]}
        elif path == "/api/stlc/cycles/regression/completion":
            evidence_version = "a" * 64
            if r.request.method == "POST":
                completion_requests.append(r.request.post_data_json)
            result = {
                "cycle": saved_cycle,
                "counts": {"passed": 1, "failed": 0, "blocked": 0, "not-run": 0},
                "total": 1,
                "matrix": [{"case_ids": ["TC-001"], "passed": True}],
                "defects": [{"title": "Known limitation", "severity": "minor", "status": "open"}],
                "evidence_version": evidence_version,
                "completion": (
                    completion_requests[-1]
                    | {"created_by": "lead", "created_at": "2026-10-13T10:00:00Z"}
                    if completion_requests
                    else None
                ),
            }
        elif path.endswith("/cancel"):
            cancellations.append(path)
            result = {"cancelled": True}
        elif path == "/api/workflow/ba-review":
            r.fulfill(status=503, json={"detail": "BA provider unavailable."})
            return
        elif path == "/api/workflow/requirements/document":
            result = {
                "description": handoff["request"]["description"],
                "filename": "Requirements.pdf",
            }
        elif path == "/api/workflow/knowledge-context":
            result = {
                "stage": r.request.post_data_json["stage"],
                "delivery": "Reference context supplied before generation.",
                "domain": {
                    "enabled": False,
                    "selected": False,
                    "products": [],
                    "journeys": [],
                    "approved_rules": [],
                    "calculation": None,
                },
                "topics": [],
                "shared_rules": [],
                "request_rules": [],
                "approved_sources": [],
                "uploaded_brd_present": False,
                "limitations": [],
                "notice": "Reference-only context.",
                "prepared_at": "2026-10-13T10:00:00Z",
                "fingerprint": "fixture",
                "request_fingerprint": "fixture",
            }
        elif path == "/api/workflow/intent":
            if r.request.post_data_json["description"] == "Generate automated test cases.":
                r.fulfill(
                    json={
                        "workflow": "clarify",
                        "summary": "Automated tests requested.",
                        "questions": ["Which testing type should the cases cover?"],
                        "generation_target": "automation",
                        "testing_type": None,
                    }
                )
                return
            result = {
                "workflow": "stories",
                "summary": "Create explicitly requested user stories.",
                "questions": [],
                "generation_target": r.request.post_data_json["generation_target"],
                "testing_type": r.request.post_data_json["manual_testing_type"],
            }
        elif path == "/api/workflow/stories":
            assert r.request.post_data_json["llm_model"] == provider
            pending_stories.append(r)
            return
        elif path == "/api/workflow/test-plan":
            payload = r.request.post_data_json
            assert payload["request"]["llm_model"] == provider
            assert payload["stories"] == handoff["stories"]
            result = {
                "scope": "Cover health endpoint responses. Exclude unrelated services.",
                "risks": (
                    "- High priority: service availability. Exercise recovery.\n"
                    "- Medium priority: stale status."
                ),
                "exit_criteria": "1. All smoke tests pass.\n2. Critical defects are resolved.",
                "knowledge_sources": ["WORKSPACE-TESTING"],
                "knowledge_limitations": [],
            }
        elif path == "/api/workflow/jira-stories":
            payload = r.request.post_data_json
            assert payload["project_key"] == "TEST"
            assert payload["selected_story_ids"] == ["ST-001"]
            assert payload["approved_by"] == {"ST-001": "Story Reviewer"}
            result = {
                "results": [
                    {
                        "story_id": "ST-001",
                        "status": "created",
                        "issue_key": "TEST-123",
                        "url": "https://jira.example/browse/TEST-123",
                    }
                ]
            }
        elif path == "/api/workflow/scenarios":
            assert r.request.post_data_json["request"]["llm_model"] == provider
            result = handoff["scenarios"]
            assert r.request.post_data_json["stories"] == handoff["stories"]
            assert "REVIEWED TEST PLAN" in r.request.post_data_json["request"]["additional_context"]
        elif path in ("/api/workflow/validate-stories", "/api/workflow/validate-scenarios"):
            result = r.request.post_data_json
            if path.endswith("validate-stories") and not result["stories"]["stories"][0]["title"]:
                r.fulfill(
                    status=422, json={"detail": "Story title must contain at least 3 characters"}
                )
                return
        elif path == "/api/workflow/test-cases":
            assert r.request.post_data_json["request"]["llm_model"] == provider
            calls.append(r.request.post_data_json)
            result = {
                "suite": suite,
                "validation": {"passed": True, "score": 100},
                "source_request": r.request.post_data_json["request"],
            }
        elif path == "/api/workflow/execution-plan":
            result = {
                "ready": True,
                "reason": "Configured feature project",
                "cases": [
                    {
                        "feature_file": "Features/generated.feature",
                        "scenario": "Health is available",
                    }
                ],
            }
        elif path == "/api/execution":
            result = {
                "results": r.request.post_data_json["results"],
                "passed": 1,
                "failed": 0,
                "blocked": 0,
                "total": 1,
                "not_run": 0,
                "pass_rate": 100,
            }
        elif path == "/api/workflow/execute":
            result = {
                "status": "passed",
                "passed": 1,
                "failed": 0,
                "skipped": 0,
                "test_results": [{"name": "HealthIsAvailable", "status": "Passed"}],
            }
        if path in (
            "/api/workflow/scenarios",
            "/api/workflow/test-cases",
            "/api/workflow/execution-plan",
            "/api/workflow/execute",
        ):
            pending_stages[path] = (r, result)
            return
        r.fulfill(json=result)

    with pw.sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", route)

        def stage_popup(button, endpoint, title, *, background=False, cancel=False, fail=False):
            with page.expect_request(lambda request: urlparse(request.url).path == endpoint):
                page.locator(button).click()
            pw.expect(page.locator("#generation-overlay")).to_be_visible()
            pw.expect(page.locator("#generation-overlay-title")).to_have_text(title)
            pw.expect(page.locator("#cancel-generation-overlay")).to_be_visible()
            pw.expect(page.locator("#background-generation-overlay")).to_be_visible()
            request, result = pending_stages.pop(endpoint)
            if background:
                page.locator("#background-generation-overlay").click()
                pw.expect(page.locator("#generation-overlay")).to_be_hidden()
                pw.expect(page.locator("#stop-generation")).to_be_visible()
                banner = page.locator("#background-run-tray")
                pw.expect(banner).to_be_visible()
                pw.expect(banner).to_have_attribute("data-compact", "true")
                assert banner.evaluate("node => getComputedStyle(node).position") == "fixed"
                pw.expect(page.locator("#reopen-generation")).to_have_text("Open")
                page.click("#reopen-generation")
                pw.expect(page.locator("#generation-overlay-title")).to_have_text(title)
                page.click("#background-generation-overlay")
            if cancel:
                page.locator(
                    "#stop-generation" if background else "#cancel-generation-overlay"
                ).click()
                pw.expect(page.locator("#stage-status")).to_contain_text("cancelled")
                pw.expect(page.locator(button)).to_be_enabled()
                assert (
                    f"/api/generation/{request.request.headers['x-request-id']}/cancel"
                    in cancellations
                )
                request.fulfill(json=result)
            elif fail:
                request.fulfill(status=503, json={"detail": "Stage provider unavailable"})
                pw.expect(page.locator("#stage-status")).to_contain_text(
                    "Stage provider unavailable"
                )
            else:
                request.fulfill(json=result)
            pw.expect(page.locator("#generation-overlay")).to_be_hidden()
            pw.expect(page.locator("#stop-generation")).to_be_hidden()

        page.goto("http://localhost/")
        page.locator("#description").focus()
        pw.expect(page.locator("#description")).to_be_focused()
        pw.expect(page.get_by_role("tab")).to_have_count(9)
        pw.expect(page.locator(".stage-workspace")).to_be_hidden()
        provider_box = page.locator("#llm-model").bounding_box()
        run_box = page.locator("#generate").bounding_box()
        assert abs(provider_box["y"] - run_box["y"]) < 40
        page.screenshot(path="/tmp/workflow-input.png", full_page=True)
        pw.expect(page.get_by_role("heading", name="Describe your task")).to_be_visible()
        pw.expect(page.locator("#generate-form #llm-model")).to_be_visible()
        pw.expect(page.locator("#output-target")).to_be_hidden()
        pw.expect(page.locator("#manual-testing-type")).to_be_hidden()
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        pw.expect(page.locator("#llm-model")).to_be_visible()
        provider_box = page.locator("#llm-model").bounding_box()
        run_box = page.locator("#generate").bounding_box()
        assert 0 < run_box["y"] - provider_box["y"] - provider_box["height"] < 100
        page.screenshot(path="/tmp/workflow-input-mobile.png", full_page=True)
        page.set_viewport_size({"width": 1440, "height": 1000})
        if mode == "manual":
            page.locator("#description").fill("Generate automated test cases.")
            page.locator("#generate").click()
            page.locator("#task-interpretation").get_by_role(
                "link", name="Open test planning"
            ).click()
            pw.expect(page.locator("#manual-testing-type")).to_have_value("")
            page.locator("#manual-testing-type").select_option("api")
            page.locator("#plan-scope").fill("Health endpoint")
            page.locator("#plan-risks").fill("Service availability")
            page.locator("#plan-exit-criteria").fill("Smoke tests pass")
            page.get_by_role("button", name="Save plan and continue to requirements").click()
            pw.expect(page.locator("h1")).to_have_text("Requirements")
            pw.expect(page.locator("#generate")).to_be_enabled()
        if mode == "automation":
            page.locator("#requirement-file").set_input_files(
                {
                    "name": "Requirements.pdf",
                    "mimeType": "application/pdf",
                    "buffer": b"Browser upload fixture",
                }
            )
            pw.expect(page.locator("h1")).to_have_text("Requirements")
            page.get_by_role("tab", name="BRD validation").click()
            page.locator("#ba-review").click()
            pw.expect(page.locator("#ba-status")).to_have_text("BA provider unavailable.")
            page.get_by_role("button", name="Edit requirements").click()
            pw.expect(page.locator("#file-name")).to_have_text("Requirements.pdf")
            pw.expect(page.locator("#file-type")).to_have_text("PDF")
            pw.expect(page.locator("#description")).to_have_value("")
        else:
            page.locator("#description").fill(handoff["request"]["description"])
        page.locator("#generate").click()
        pw.expect(page.locator("#status")).to_contain_text("Story Agent")
        pw.expect(page.locator(".stage-workspace")).to_be_hidden()
        page.wait_for_timeout(100)
        assert pending_stories
        assert (
            pending_stories[-1].request.post_data_json["description"]
            == handoff["request"]["description"]
        )
        pw.expect(page.locator("#generation-overlay")).to_be_visible()
        pw.expect(page.locator("#generation-overlay-title")).to_contain_text(
            "Understanding your request"
        )
        pw.expect(page.locator("#background-generation-overlay")).to_be_visible()
        pw.expect(page.locator("#generate")).to_be_disabled()
        pending_stories.pop().fulfill(status=503, json={"detail": "Story provider unavailable"})
        pw.expect(page.locator("#status")).to_contain_text("Story provider unavailable")
        pw.expect(page.locator(".stage-workspace")).to_be_hidden()
        pw.expect(page.locator("#generation-overlay")).to_be_hidden()
        page.locator("#generate").click()
        pw.expect(page.locator("#status")).to_contain_text("Story Agent")
        page.wait_for_timeout(100)
        cancelled_request = pending_stories.pop()
        request_id = cancelled_request.request.headers["x-request-id"]
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path="/tmp/story-generation-popup.png", full_page=True)
        if mode == "automation":
            page.locator("#background-generation-overlay").click()
            page.locator("#stop-generation").click()
        else:
            page.locator("#cancel-generation-overlay").click()
        pw.expect(page.locator("#status")).to_contain_text("Task orchestration cancelled")
        pw.expect(page.locator("#generate")).to_be_enabled()
        assert f"/api/generation/{request_id}/cancel" in cancellations
        cancelled_request.fulfill(json=handoff["stories"])
        pw.expect(page.locator(".stage-workspace")).to_be_hidden()
        pw.expect(page.locator("#generation-overlay")).to_be_hidden()
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.locator("#generate").click()
        pw.expect(page.locator("#status")).to_contain_text("Story Agent")
        page.wait_for_timeout(100)
        page.locator("#background-generation-overlay").click()
        pw.expect(page.locator("#generation-overlay")).to_be_hidden()
        pw.expect(page.locator("#stop-generation")).to_be_visible()
        pw.expect(page.locator("#generate")).to_be_disabled()
        pw.expect(page.locator("#status")).to_contain_text("background")
        pw.expect(page.locator(".stage-workspace")).to_be_hidden()
        pending_stories.pop().fulfill(json=handoff["stories"])
        pw.expect(page.locator("#stage-panel-2")).to_be_visible()
        if mode == "automation":
            pw.expect(page.locator("#description")).to_have_value("")
            pw.expect(page.locator("#file-preview")).to_be_hidden()
            pw.expect(page.locator("#file-name")).to_have_text("Requirements.pdf")
            pw.expect(page.locator("#file-type")).to_have_text("PDF")
            pw.expect(page.locator("#character-count")).to_have_text("0 characters")
        else:
            pw.expect(page.locator("#description")).to_have_value(handoff["request"]["description"])
        pw.expect(page.get_by_role("tab")).to_have_count(9)
        pw.expect(page.locator('.studio-layout[data-quality-view="requirements"]')).to_be_hidden()
        pw.expect(page.locator("h1")).to_have_text("Stories")
        page.locator("#stage-tab-1").focus()
        page.keyboard.press("ArrowRight")
        pw.expect(page.get_by_role("tab", name="BRD validation")).to_be_focused()
        page.keyboard.press("ArrowRight")
        pw.expect(page.locator("#stage-tab-2")).to_be_focused()
        pw.expect(page.locator("#story-cards")).to_contain_text("ST-001")
        pw.expect(page.locator("#stage-status")).to_contain_text("Stories ready")
        first_story = page.locator('[data-story-index="0"]')
        pw.expect(page.locator("#stage-stories")).to_be_disabled()
        pw.expect(page.locator("#story-jira-open")).to_be_disabled()
        pw.expect(page.locator("#review-stories")).to_be_disabled()
        page.locator("#next-story-review").click()
        pw.expect(first_story).to_be_focused()
        page.locator("#select-all-stories").uncheck()
        pw.expect(page.locator("#accept-selected-stories")).to_be_disabled()
        page.locator("#select-all-stories").check()
        page.locator("#accept-selected-stories").click()
        pw.expect(page.locator("#story-reviewer-error")).to_be_visible()
        pw.expect(page.locator("#stories-accepted-by")).to_be_focused()
        pw.expect(first_story.locator(".story-review-state")).to_have_text("Review required")
        page.locator("#stories-accepted-by").fill(" ")
        first_story.locator(".story-accept").click()
        pw.expect(page.locator("#story-reviewer-error")).to_be_visible()
        page.locator("#stories-accepted-by").fill("Story Reviewer")
        if mode == "automation":
            first_story.locator(".story-check").uncheck()
            assert page.locator("#select-all-stories").evaluate("el => el.indeterminate")
            pw.expect(page.locator("#story-selection-count")).to_have_text("1 selected")
            page.locator("#select-all-stories").check()
            page.locator("#accept-selected-stories").click()
            pw.expect(page.locator('[data-story-index="1"] .story-edit-status')).to_contain_text(
                "accepted by Story Reviewer"
            )
        else:
            first_story.locator(".story-accept").click()
        pw.expect(first_story.locator(".story-review-state")).to_have_text("Accepted")
        pw.expect(first_story.locator(".story-edit-status")).to_contain_text(
            "accepted by Story Reviewer"
        )
        pw.expect(page.locator("#accept-selected-stories")).to_be_disabled()
        pw.expect(page.locator("#review-stories")).to_be_enabled()
        pw.expect(page.locator("#stage-stories")).to_be_disabled()
        pw.expect(page.locator("#stage-stories")).to_have_attribute(
            "title",
            "Stories are already created. Change the requirements to create new stories.",
        )
        page.locator("#select-all-stories").uncheck()
        first_story.locator(".story-check").check()
        pw.expect(page.locator("#story-jira-open")).to_be_enabled()
        page.locator("#story-jira-open").click()
        pw.expect(page.locator("#story-jira-selection")).to_have_text(
            "1 selected approved stories to create."
        )
        page.locator("#story-jira-create").click()
        pw.expect(page.locator("#story-jira-status")).to_contain_text("valid project key")
        page.locator("#story-jira-project").fill("TEST")
        page.locator("#story-jira-create").click()
        pw.expect(page.locator("#story-jira-results")).to_contain_text("TEST-123")
        pw.expect(page.locator("#story-jira-create")).to_be_disabled()
        page.locator("#story-jira-close").click()
        pw.expect(page.locator("#story-jira-open")).to_be_disabled()
        first_story.locator(".story-open-edit").click()
        pw.expect(first_story.get_by_role("dialog")).to_be_visible()
        pw.expect(first_story.get_by_role("button", name="Update", exact=True)).to_be_visible()
        pw.expect(first_story.get_by_role("button", name="Discard", exact=True)).to_be_visible()
        first_story.locator('[data-field="title"]').fill("")
        pw.expect(first_story.locator(".story-check")).to_be_disabled()
        pw.expect(page.locator("#accept-selected-stories")).to_be_disabled()
        pw.expect(first_story.locator(".story-accept")).to_be_disabled()
        pw.expect(page.locator("#review-stories")).to_be_disabled()
        first_story.locator(".story-save").click()
        pw.expect(first_story.locator(".story-dialog-status")).to_contain_text("at least 3")
        pw.expect(first_story.locator(".story-edit")).to_be_visible()
        pw.expect(first_story.locator(".story-accept")).to_be_disabled()
        first_story.locator('[data-field="title"]').fill("Review the supplied requirements")
        first_story.locator(".story-save").click()
        pw.expect(page.locator("#stage-status")).to_contain_text("ST-001 changes saved")
        pw.expect(first_story.locator("h3")).to_have_text("Review the supplied requirements")
        pw.expect(first_story.get_by_role("dialog")).not_to_be_visible()
        pw.expect(page.locator("#review-stories")).to_be_disabled()
        if mode == "automation":
            pw.expect(page.locator('[data-story-index="1"] .story-review-state')).to_have_text(
                "Accepted"
            )
        first_story.locator(".story-accept").click()
        pw.expect(page.locator("#review-stories")).to_be_enabled()
        handoff["stories"]["stories"][0]["title"] = "Review the supplied requirements"
        page.locator("#review-stories").click()
        pw.expect(page.locator("h1")).to_have_text("Test planning")
        plan_checkmark = page.locator("#stage-tab-8 .stage-indicator")
        pw.expect(plan_checkmark).to_be_hidden()
        pw.expect(page.locator("#plan-scope")).to_have_value(
            "• Cover health endpoint responses.\n• Exclude unrelated services."
        )
        pw.expect(page.locator("#plan-risks")).to_have_value(
            "• High priority: service availability. Exercise recovery.\n"
            "• Medium priority: stale status."
        )
        pw.expect(page.locator("#plan-exit-criteria")).to_have_value(
            "• All smoke tests pass.\n• Critical defects are resolved."
        )
        pw.expect(page.locator("#generation-overlay")).to_be_hidden()
        pw.expect(page.get_by_role("heading", name="Test lead evaluation")).to_be_visible()
        pw.expect(page.locator("#output-target option")).to_have_text(
            [
                "Manual functional tests",
                "Automated tests (BDD / Gherkin)",
                "Non-functional tests",
                "Manual + automated tests",
            ]
        )
        page.locator("#output-target").select_option(mode)
        expected_types = ["performance", "database"] if mode == "non_functional" else ["api", "ui"]
        assert (
            page.locator("#manual-testing-type option").evaluate_all(
                "options => options.map(option => option.value)"
            )
            == expected_types
        )
        if mode == "non_functional":
            page.locator("#manual-testing-type").select_option("database")
        with page.expect_response("**/api/workflow/test-plan"):
            page.locator("#draft-test-plan").click()
        pw.expect(page.locator("#generation-overlay")).to_be_hidden()
        page.locator("#test-plan-knowledge summary").click()
        pw.expect(page.locator("#test-plan-sources")).to_have_text("WORKSPACE-TESTING")
        page.locator("#plan-scope").fill("Health endpoint responses")
        page.locator("#plan-risks").fill("Service availability is the highest priority.")
        page.locator("#plan-exit-criteria").fill("All smoke tests pass.")
        page.locator("#test-planning-form button[type=submit]").click()
        pw.expect(page.locator("#test-plan-status")).to_contain_text("approve the AI draft")
        page.locator("#test-plan-evaluation").fill("Scope, risk and exit criteria reviewed.")
        page.locator("#approve-test-plan").check()
        page.locator("#test-planning-form button[type=submit]").click()
        pw.expect(page.locator("h1")).to_have_text("Scenarios")
        pw.expect(page.locator("#scenario-plan-scope li")).to_have_text("Health endpoint responses")
        pw.expect(plan_checkmark).to_be_visible()
        pw.expect(page.locator("#scenario-test-options-label")).to_contain_text(
            "Database testing" if mode == "non_functional" else "API testing"
        )
        stage_popup(
            "#stage-scenarios", "/api/workflow/scenarios", "Generating test scenarios", cancel=True
        )
        pw.expect(page.locator("#review-scenarios")).to_be_disabled()
        stage_popup(
            "#stage-scenarios",
            "/api/workflow/scenarios",
            "Generating test scenarios",
            background=True,
        )
        pw.expect(page.locator("#scenario-cards")).to_contain_text("SC-001")
        pw.expect(page.locator("#stage-status")).to_contain_text("Scenarios ready")
        first_scenario = page.locator('[data-scenario-index="0"]')
        first_scenario.locator(".scenario-open-edit").click()
        pw.expect(first_scenario.get_by_role("dialog")).to_be_visible()
        first_scenario.locator('[data-field="title"]').fill("Discard this draft")
        pw.expect(page.locator("#accept-scenarios")).to_be_disabled()
        pw.expect(page.locator("#scenario-review-progress")).to_contain_text("unsaved")
        if mode == "manual":
            page.reload()
            pw.expect(page.locator("#accept-scenarios")).to_be_disabled()
            first_scenario.locator(".scenario-open-edit").click()
            pw.expect(first_scenario.locator('[data-field="title"]')).to_have_value(
                "Discard this draft"
            )
        first_scenario.locator(".scenario-discard").click()
        pw.expect(first_scenario.get_by_role("dialog")).not_to_be_visible()
        pw.expect(first_scenario.locator("h3")).to_have_text("Read the supplied source")
        first_scenario.locator(".scenario-open-edit").click()
        first_scenario.locator('[data-field="title"]').fill("Updated scenario title")
        pw.expect(page.locator("#review-scenarios")).to_be_disabled()
        first_scenario.locator(".scenario-update").click()
        pw.expect(page.locator("#stage-status")).to_contain_text("Scenario updated")
        first_scenario = page.locator('[data-scenario-index="0"]')
        pw.expect(first_scenario.locator("h3")).to_have_text("Updated scenario title")
        handoff["scenarios"]["scenarios"][0]["title"] = "Updated scenario title"
        pw.expect(page.locator("#review-scenarios")).to_be_disabled()
        page.locator("#accept-scenarios").click()
        pw.expect(page.locator("#scenario-reviewer-error")).to_be_visible()
        pw.expect(page.locator("#scenarios-accepted-by")).to_be_focused()
        page.locator("#scenarios-accepted-by").fill("Scenario Reviewer")
        page.locator("#accept-scenarios").click()
        pw.expect(first_scenario.locator(".scenario-review-state")).to_have_text(
            "Approved by Scenario Reviewer"
        )
        pw.expect(page.locator("#review-scenarios")).to_be_enabled()
        page.locator("#review-scenarios").click()
        stage_popup("#stage-cases", "/api/workflow/test-cases", "Generating test cases", fail=True)
        pw.expect(page.locator("#review-cases")).to_be_disabled()
        stage_popup("#stage-cases", "/api/workflow/test-cases", "Generating test cases")
        pw.expect(page.locator("#results")).to_be_visible()
        approval_context = page.evaluate("window.workflowApprovalContext()")
        assert approval_context["story_approvals"]["ST-001"] == "Story Reviewer"
        assert approval_context["scenario_approvals"]["SC-001"] == "Scenario Reviewer"

        for control in (
            "suite-view-menu",
            "accepted-by",
            "accept-selected",
            "suite-download-menu",
        ):
            pw.expect(page.locator(f"#{control}")).to_be_visible()
        page.locator(".suite-jira summary").click()
        pw.expect(page.locator("#jira-key")).to_be_visible()
        pw.expect(page.locator("#jira")).to_be_visible()
        page.locator(".suite-jira summary").click()
        assert calls[0]["request"]["generation_target"] == (
            "manual" if mode == "non_functional" else mode
        )
        assert calls[0]["request"]["manual_testing_type"] == (
            "database" if mode == "non_functional" else "api"
        )
        assert calls[0]["request"]["description"] == handoff["request"]["description"]
        assert calls[0]["stories"] == handoff["stories"]
        assert calls[0]["scenarios"] == handoff["scenarios"]

        def confirm_readiness():
            page.locator("#execution-build").fill("build-1")
            page.locator("#execution-environment").fill("QA")
            page.locator("#execution-suite-reviewed").check()
            page.locator("#execution-data-ready").check()
            page.locator("#execution-readiness-form button[type=submit]").click()
            pw.expect(page.locator("#execution-readiness-status")).to_contain_text(
                "Ready for build-1"
            )

        if mode == "automation":
            page.locator("#review-cases").click()
            pw.expect(page.locator("h1")).to_have_text("Automation packs")
            stage_popup(
                '#automation-workspace a[href="/?view=execution"]',
                "/api/workflow/execution-plan",
                "Preparing the execution plan",
            )
            pw.expect(page.locator("#stage-run")).to_be_disabled()
            confirm_readiness()
            pw.expect(page.locator("#stage-execution-list")).to_contain_text("generated.feature")
            page.locator('.primary-nav a[href="/?view=test-cases"]').click()
            stage_popup(
                '.primary-nav a[href="/?view=execution"]',
                "/api/workflow/execution-plan",
                "Preparing the execution plan",
                fail=True,
            )
            pw.expect(page.locator("#stage-run")).to_be_disabled()
            page.locator('.primary-nav a[href="/?view=test-cases"]').click()
            stage_popup(
                '.primary-nav a[href="/?view=execution"]',
                "/api/workflow/execution-plan",
                "Preparing the execution plan",
            )
            pw.expect(page.locator("#stage-run")).to_be_enabled()
            stage_popup(
                "#stage-run",
                "/api/workflow/execute",
                "Running test execution",
                background=True,
                cancel=True,
            )
            pw.expect(page.locator("#stage-execution-results")).to_be_empty()
            stage_popup(
                "#stage-run", "/api/workflow/execute", "Running test execution", background=True
            )
            pw.expect(page.locator("#stage-execution-results")).to_contain_text("HealthIsAvailable")
            pw.expect(page.locator("#stage-execution-results")).to_contain_text("Passed")
        else:
            page.locator("#review-cases").click()
            pw.expect(page.locator("h1")).to_have_text("Execution")
            pw.expect(page.locator("#stage-run")).to_be_hidden()
            pw.expect(page.locator("#stage-execution-reason")).to_be_hidden()
            pw.expect(page.locator("#save-stage-manual")).to_be_disabled()
            confirm_readiness()
            page.locator(".stage-manual-row select").select_option("passed")
            page.locator(".stage-manual-row textarea").fill("Observed HTTP 200 in test environment")
            page.locator("#save-stage-manual").click()
            pw.expect(page.locator("#stage-status")).to_contain_text(
                "Manual results saved: 1 passed"
            )
        if mode == "manual":
            page.get_by_role("button", name="Continue to test completion").click()
            page.locator("#completion-cycle").select_option("regression")
            pw.expect(page.locator("#completion-evidence")).to_contain_text("Known limitation")
            page.locator("#copy-draft-exit-criteria").click()
            pw.expect(page.locator("#completion-criteria")).to_have_value("• All smoke tests pass.")
            page.locator("#completion-criteria-status").select_option("met")
            page.locator("#completion-risks").fill("Known minor limitation.")
            page.locator("#completion-decision").select_option("proceed")
            page.locator("#completion-rationale").fill("The smoke tests passed.")
            page.locator("#test-completion-form button[type=submit]").click()
            pw.expect(page.locator("#completion-status")).to_contain_text("Recommendation recorded")
            assert completion_requests[0]["evidence_version"] == "a" * 64
        page.locator('.primary-nav a[href="/?view=stories"]').click()
        page.screenshot(path="/tmp/workflow-desktop.png", full_page=True)
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path="/tmp/workflow-mobile.png", full_page=True)
        page.evaluate("document.documentElement.dataset.theme='dark'")
        page.screenshot(path="/tmp/workflow-dark.png", full_page=True)
        first_story.locator(".story-open-edit").click()
        first_story.locator('[data-field="title"]').fill("Unaccepted draft change")
        if mode == "automation":
            page.reload()
            pw.expect(first_story.locator(".story-review-state")).to_have_text("Unsaved edits")
            first_story.locator(".story-open-edit").click()
            pw.expect(first_story.locator('[data-field="title"]')).to_have_value(
                "Unaccepted draft change"
            )
        assert page.evaluate("suite") is not None
        first_story.locator(".story-cancel-edit").click()
        pw.expect(first_story.get_by_role("dialog")).not_to_be_visible()
        assert page.evaluate("suite") is not None
        pw.expect(first_story.locator("h3")).to_have_text("Review the supplied requirements")
        pw.expect(first_story.locator(".story-review-state")).to_have_text("Accepted")
        pw.expect(page.locator("#review-stories")).to_be_enabled()
        first_story.locator(".story-open-edit").click()
        first_story.locator('[data-field="title"]').fill("Discard with Escape")
        page.keyboard.press("Escape")
        pw.expect(first_story.get_by_role("dialog")).not_to_be_visible()
        pw.expect(first_story.locator(".story-open-edit")).to_be_focused()
        pw.expect(first_story.locator("h3")).to_have_text("Review the supplied requirements")
        if mode == "manual":
            page.get_by_role("tab", name="Test cases").click()
            page.locator("#case-test-options").get_by_role("link", name="Edit test plan").click()
            page.locator("#manual-testing-type").select_option("ui")
            assert page.evaluate("suite") is not None
            with page.expect_response("**/api/workflow/test-plan"):
                page.locator("#draft-test-plan").click()
            pw.expect(page.locator("#generation-overlay")).to_be_hidden()
            page.locator("#test-plan-evaluation").fill("Updated for UI coverage.")
            page.locator("#approve-test-plan").check()
            page.locator("#test-planning-form button[type=submit]").click()
            pw.expect(page.locator("#stage-status")).to_contain_text("Regenerate scenario coverage")
            pw.expect(page.locator("#scenario-test-options-label")).to_contain_text("UI testing")
            assert page.evaluate("suite") is None
            pw.expect(page.locator("#stage-scenarios")).to_be_enabled()
        page.locator("#sidebar-toggle").click()
        page.locator('.primary-nav a[href="/"]').click()
        page.locator("#description").fill("Changed requirement: read a different BRD document")
        pw.expect(page.locator(".stage-workspace")).to_be_hidden()
        pw.expect(page.locator("#generate")).to_be_visible()
        pw.expect(page.locator("#stage-run")).to_be_disabled()
        pw.expect(page.locator("#stage-execution-results")).to_be_empty()
        assert page.evaluate("suite") is None
        assert not errors
        browser.close()
