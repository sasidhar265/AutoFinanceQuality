"""BA document review is visible within Requirements and safe to render."""

import os
from urllib.parse import urlparse

import pytest

from tests.e2e.test_mobile_navigation_browser import mobile_route
from tests.unit.test_business_analyst import assessment


@pytest.mark.skipif(os.getenv("RUN_BROWSER_TESTS") != "1", reason="Opt-in browser check")
@pytest.mark.parametrize("provider", ["codex", "openai"])
def test_ba_review_upload_summary_and_source_invalidation(provider):
    pw = pytest.importorskip("playwright.sync_api")
    errors, requests, pending_reviews = [], [], []
    report = assessment(topics=("products", "journey", "costs")).model_dump() | {
        "assessed_at": "2026-10-09T10:00:00Z",
        "document_fingerprint": "a" * 64,
        "knowledge_fingerprint": "b" * 64,
        "knowledge_sources": [],
        "knowledge_limitations": ["No effective approved business sources available."],
        "business_approval": "not_granted",
        "regulatory_compliance": "not_assessed",
        "outcome": "needs_clarification",
        "summary": "<img src=x onerror=alert(1)> Document review summary.",
        "findings": [
            {
                "severity": severity,
                "title": title,
                "reason": "This decision needs a documented owner response.",
                "recommendation": "Confirm the expected behavior with the owner.",
                "document_quote": "Uploaded BRD describes quotation deposit validation.",
                "evidence": [],
            }
            for severity, title in [
                ("blocker", "Confirm the quotation scope"),
                ("major", "Clarify deposit eligibility"),
            ]
        ],
    }
    from app.services.domain_knowledge import guide_knowledge_sources

    sources = guide_knowledge_sources()
    report["knowledge_sources"] = [{k: v for k, v in s.items() if k != "content"} for s in sources]
    for topic, status, quote in [
        ("products", "gap", "Personal Contract Purchase"),
        ("costs", "covered", "Purchase-finance reconciliation"),
    ]:
        check = next(c for c in report["domain_checks"] if c["topic_id"].endswith(":" + topic))
        check.update(
            status=status,
            gap_origin="brd" if status == "gap" else "none",
            reason="The comparison identifies product definition and quotation evidence.",
            recommendation="Confirm the product definition and approved quotation component rules.",
            document_quote="Uploaded BRD describes quotation deposit validation.",
            evidence=[{"source_id": check["topic_id"], "quote": quote}],
        )
    report["domain_validation"] = {
        "status": "needs_clarification",
        "alignment_percent": 66.7,
        "alignment_assessable": 3,
        "alignment_unassessable": 0,
        "topics_available": 3,
        "topics_reviewed": 3,
        "covered": 2,
        "gaps": 1,
        "conflicts": 0,
        "not_applicable": 0,
        "evidence_verified": True,
        "authority": "reference_only",
    }

    def route(request):
        path = urlparse(request.request.url).path
        if path == "/api/llm/models":
            request.fulfill(
                json={
                    "models": [
                        {
                            "model": "auto-fallback",
                            "display_name": "Automatic fallback",
                            "can_use": True,
                            "reason": "Test route",
                        },
                        {
                            "model": provider,
                            "display_name": provider,
                            "can_use": True,
                            "reason": "Test route",
                        },
                    ]
                }
            )
        elif path == f"/api/llm/models/{provider}/access":
            request.fulfill(
                json={
                    "model": provider,
                    "display_name": provider,
                    "can_use": True,
                    "policy": "Test route",
                    "reason": "Available for review",
                }
            )
        elif path == "/api/health":
            request.fulfill(
                json={
                    "ok": True,
                    "openai_model": "gpt-5.4",
                    "gemini_model": "gemini-test",
                    "openai_configured": True,
                }
            )
        elif path == "/api/workflow/knowledge-context":
            from app.core.config import Settings
            from app.schemas.models import GenerateRequest
            from app.services.knowledge_context import knowledge_context

            payload = request.request.post_data_json
            request.fulfill(
                json=knowledge_context(
                    GenerateRequest.model_validate(payload["request"]), payload["stage"], Settings()
                )
            )
        elif path == "/api/workflow/ba-review":
            assert request.request.post_data_json["llm_model"] == provider
            requests.append(request.request.post_data_json)
            pending_reviews.append(request)
        elif path == "/api/workflow/intent":
            pytest.fail("An admin reviewing an attached BRD should bypass prompt orchestration")
        elif path == "/api/workflow/requirements/document":
            request.fulfill(
                json={
                    "description": "Uploaded BRD describes quotation deposit validation.",
                    "uploaded_brd_receipt": "server-receipt",
                    "filename": "BRD.txt",
                }
            )
        elif path.startswith("/api/generation/") and path.endswith("/events"):
            request.fulfill(
                json={
                    "events": [
                        {
                            "sequence": 1,
                            "timestamp": "2026-10-09T10:00:00Z",
                            "agent": "BA Agent review",
                            "status": "success",
                            "action": "ba_review_knowledge",
                            "summary": "Reviewed BRD scope and domain knowledge <img src=x>.",
                        }
                    ]
                    if requests
                    else [],
                    "complete": bool(requests),
                }
            )
        else:
            if urlparse(request.request.url).path == "/api/auth/profile":
                request.fulfill(
                    json={
                        "username": "reviewer",
                        "display_name": "Reviewer",
                        "initials": "RE",
                        "is_admin": True,
                    }
                )
            else:
                mobile_route(request)

    with pw.sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", route)
        page.goto("http://localhost/")
        assert page.get_by_role("link", name="BA Agent", exact=True).count() == 0
        pw.expect(page.locator("h1")).to_have_text("Requirements")
        pw.expect(page.locator("#ba-review")).to_be_hidden()
        workflow = page.get_by_role("region", name="Your agent workflow")
        pw.expect(workflow.get_by_role("link")).to_have_text(
            ["Describe a task", "Review BRD", "Create stories"]
        )
        pw.expect(page.locator("#agent-workflow-steps")).to_be_hidden()
        pw.expect(workflow).not_to_contain_text("ManualTestCaseGeneratorAgent")
        actions = page.locator("#test-studio .generation-actions > button:visible").evaluate_all(
            "elements => elements.map(element => { const r = element.getBoundingClientRect(); "
            "return {top: r.top, height: r.height}; })"
        )
        tops = [action["top"] for action in actions]
        assert max(tops) - min(tops) < 1
        assert all(action["height"] >= 44 for action in actions)
        page.wait_for_function("() => !document.getElementById('llm-model').disabled")
        page.locator("#requirement-file").set_input_files(
            {"name": "BRD.txt", "mimeType": "text/plain", "buffer": b"Quotation deposit validation"}
        )
        pw.expect(page.locator("h1")).to_have_text("Requirements")
        pw.expect(page.locator("#generation-overlay")).to_be_hidden()
        pw.expect(page.locator("#review-brd-task")).to_be_visible()
        pw.expect(page.locator("#llm-model")).to_have_value("auto-fallback")
        page.locator("#llm-model").select_option(provider)
        pw.expect(page.locator("#model-access-title")).to_have_text("AI route available")
        page.locator("#close-model-access").click()
        workflow.get_by_role("link", name="Create stories").click()
        pw.expect(page.locator("h1")).to_have_text("Stories")
        page.get_by_role("tab", name="Requirements").click()
        workflow.get_by_role("link", name="Review BRD").click()
        pw.expect(page.locator("h1")).to_have_text("BRD validation")
        review_panel = page.locator(".brd-validation-panel")
        pw.expect(workflow).to_contain_text("How BRD review works")
        pw.expect(workflow).to_contain_text("scope, clarity and testability")
        pw.expect(workflow).to_contain_text("questions for the business owner")
        pw.expect(workflow.get_by_role("link")).to_have_text(
            ["Edit requirements", "Review BRD", "Check approved-source alignment"]
        )
        desktop_panel = review_panel.bounding_box()
        assert workflow.bounding_box()["x"] >= desktop_panel["x"] + desktop_panel["width"]
        page.set_viewport_size({"width": 390, "height": 844})
        mobile_panel = review_panel.bounding_box()
        assert workflow.bounding_box()["y"] >= mobile_panel["y"] + mobile_panel["height"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.set_viewport_size({"width": 1440, "height": 1000})
        workflow.get_by_role("link", name="Check approved-source alignment").click()
        pw.expect(page.locator("#validate-requirements")).to_be_visible()
        assert not requests
        if provider == "codex":
            page.get_by_role("tab", name="Requirements").click()
            page.locator("#generate").click()
        else:
            page.locator("#ba-review").click()
        pw.expect(page.locator("h1")).to_have_text("BRD validation")
        pw.expect(page.locator("#generation-overlay")).to_be_visible()
        pw.expect(page.locator("#agent-workflow-actions")).to_be_hidden()
        pw.expect(page.locator("#agent-workflow-steps")).to_be_visible()
        pw.expect(page.locator("#generation-llm-provider")).to_have_text(
            "Codex CLI" if provider == "codex" else "OpenAI API"
        )
        pw.expect(page.locator("#generation-background-events li")).to_have_count(1)
        page.click("#background-generation-overlay")
        tray = page.locator("#background-run-tray")
        pw.expect(tray).to_be_visible()
        pw.expect(page.locator("#background-run-title")).to_have_text("BA review")
        pw.expect(page.locator("#background-run-percent")).to_have_text("Working")
        page.evaluate("updateGenerationBanner({action:'validation_basis',status:'passed'})")
        pw.expect(page.locator("#background-run-percent")).to_have_text("Working")
        assert page.locator("#background-run-percent").get_attribute("aria-valuenow") is None
        pw.expect(page.locator("#reopen-generation")).to_have_text("Open")
        pw.expect(page.locator("#background-run-body")).to_be_hidden()
        assert tray.evaluate("element => getComputedStyle(element).position") == "fixed"
        pw.expect(page.locator("#background-run-time")).not_to_have_text("00:00 elapsed")
        launcher_above_banner = """() =>
            document.querySelector('.help-chat-launcher').getBoundingClientRect().bottom <
            document.getElementById('background-run-tray').getBoundingClientRect().top
        """
        page.wait_for_function(launcher_above_banner)
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_function(launcher_above_banner)
        page.locator(".help-chat-launcher").click()
        chat = page.get_by_role("dialog", name="Help chatbot")
        pw.expect(chat).to_be_visible()
        chat_bounds = chat.bounding_box()
        assert chat_bounds["y"] + chat_bounds["height"] < tray.bounding_box()["y"]
        page.keyboard.press("Escape")
        pw.expect(chat).to_be_hidden()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        bounds = tray.bounding_box()
        assert bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= 390
        assert 844 - bounds["y"] - bounds["height"] >= 15
        page.screenshot(path="/private/tmp/ba-review-banner-mobile.png", full_page=True)
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.evaluate(
            "window.recordedProgressNode = "
            "document.querySelector('#generation-background-events li')"
        )
        page.evaluate("window.navigateWorkspace('/progress')")
        pw.expect(tray).to_be_visible()
        page.click("#reopen-generation")
        pw.expect(page.locator("#generation-overlay")).to_be_visible()
        page.wait_for_function("""() =>
            getComputedStyle(document.querySelector('.help-chat-launcher')).bottom === '20px'
        """)
        pw.expect(page.locator("#generation-overlay-time")).not_to_have_text("00:00 elapsed")
        assert page.evaluate(
            "window.recordedProgressNode === "
            "document.querySelector('#generation-background-events li')"
        )
        assert len(requests) == 1
        page.click("#background-generation-overlay")
        page.evaluate("window.navigateWorkspace('/?view=brd-validation')")
        pending_reviews.pop().fulfill(json=report)
        pw.expect(page.locator("#ba-report")).to_be_visible()
        pw.expect(page.locator("#generation-validation-evidence")).to_contain_text(
            "Returned BA review outcome"
        )
        pw.expect(page.locator("#generation-validation-evidence")).not_to_contain_text(
            "Waiting for validation evidence"
        )
        pw.expect(tray).to_contain_text("Operation completed")
        pw.expect(page.locator("#background-run-percent")).to_have_text("100%")
        pw.expect(tray).to_have_attribute("data-status", "completed")
        completed_time = page.locator("#background-run-time").inner_text()
        page.click("#reopen-generation")
        pw.expect(page.locator("#generation-overlay-title")).to_have_text("BA review · Completed")
        pw.expect(page.locator("#generation-agent-label")).to_have_text("Completed")
        pw.expect(page.locator("#generation-overlay .generation-progress")).to_be_hidden()
        pw.expect(page.locator("#generation-overlay .generation-agent-pulse")).to_be_hidden()
        pw.expect(page.locator("#generation-current-agent")).to_have_text("Operation completed")
        pw.expect(page.locator("#generation-overview-status")).to_have_text("Completed")
        pw.expect(page.locator("#generation-overview-output")).to_contain_text(
            "needs clarification"
        )
        pw.expect(page.locator("#generation-next-step")).to_contain_text("resolve open questions")
        page.locator(".generation-validation summary").click()
        pw.expect(page.locator("#generation-validation-evidence")).to_be_visible()
        page.locator(".generation-request-details summary").click()
        pw.expect(page.locator("#generation-request-reference")).not_to_have_text(
            "Not assigned yet"
        )
        pw.expect(page.locator("#cancel-generation-overlay")).to_be_hidden()
        pw.expect(page.locator("#generation-overlay-time")).to_have_text(completed_time)
        pw.expect(page.locator("#generation-background-events li")).to_have_count(1)
        page.click("#background-generation-overlay")
        page.click("#dismiss-generation-progress")
        pw.expect(tray).to_be_hidden()
        pw.expect(workflow.locator(".agent-route-badge")).to_have_text("Completed")
        pw.expect(workflow).to_contain_text("BA Agent review")
        pw.expect(workflow.locator(".agent-route-step")).to_have_count(1)
        pw.expect(workflow.locator("time")).to_have_attribute("datetime", "2026-10-09T10:00:00Z")
        assert workflow.locator("img").count() == 0
        pw.expect(page.locator("#ba-report")).to_contain_text("needs clarification")
        pw.expect(page.locator(".ba-area-grid article")).to_have_count(8)
        assert requests[0]["uploaded_brd_receipt"] == "server-receipt"
        assert "Uploaded BRD" in requests[0]["description"]
        assert page.locator("#ba-report img").count() == 0
        pw.expect(page.locator(".ba-domain-validation")).to_contain_text("3 relevant guide topics")
        pw.expect(page.locator(".ba-alignment-summary")).to_contain_text("66.7%")
        pw.expect(page.locator(".ba-alignment-summary")).to_contain_text(
            "Blocked for business review"
        )
        alignment_cards = page.locator(".ba-alignment-summary article")
        first, second = [card.bounding_box() for card in alignment_cards.all()]
        assert first["y"] == second["y"]
        assert first["width"] == pytest.approx(second["width"], abs=0.1)
        assert first["height"] == second["height"]
        page.set_viewport_size({"width": 390, "height": 844})
        first, second = [card.bounding_box() for card in alignment_cards.all()]
        assert first["x"] == second["x"]
        assert first["width"] == pytest.approx(second["width"], abs=0.1)
        assert second["y"] >= first["y"] + first["height"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.set_viewport_size({"width": 1440, "height": 1000})
        pw.expect(page.locator(".ba-domain-check")).to_have_count(3)
        topic = page.locator('[data-domain-topic="UK-AUTO-FINANCE:products"]')
        topic.locator("summary").click()
        pw.expect(topic).to_contain_text("Personal Contract Purchase")
        pw.expect(topic).to_contain_text("Points considered:")
        pw.expect(topic).to_contain_text("auto-finance-uk.html#products")
        with page.expect_download() as download:
            page.click("#download-ba-validation-report")
        from pathlib import Path

        assert download.value.suggested_filename.endswith(".html")
        exported = Path(download.value.path()).read_text()
        assert "Business analysis review report" in exported
        assert "Personal Contract Purchase" in exported
        assert "66.7%" in exported
        assert "<img src=x" not in exported
        downloaded_report = browser.new_page()
        downloaded_report.set_content(exported)
        pw.expect(downloaded_report.locator("#report-findings .finding summary h4")).to_have_text(
            ["Confirm the quotation scope", "Clarify deposit eligibility"]
        )
        assert downloaded_report.locator("#report-findings .ba-finding").count() == 0
        downloaded_report.close()
        with page.expect_popup() as popup:
            page.click("#open-ba-validation-report")
        popup.value.wait_for_load_state()
        pw.expect(popup.value.locator("h1")).to_have_text("Business analysis review report")
        pw.expect(popup.value.locator(".ba-domain-check")).to_have_count(3)
        assert popup.value.locator("button").count() == 0
        pw.expect(popup.value.locator(".metrics")).to_contain_text("66.7%")
        pw.expect(popup.value.get_by_role("meter", name="Domain alignment")).to_have_attribute(
            "value", "66.7"
        )
        popup.value.set_viewport_size({"width": 390, "height": 844})
        assert popup.value.evaluate("document.documentElement.scrollWidth <= innerWidth")
        pw.expect(popup.value.locator(".ba-finding")).to_have_count(0)
        pw.expect(popup.value.locator(".finding:visible")).to_have_count(2)
        popup.value.get_by_role("radio", name="blocker · 1").check()
        pw.expect(popup.value.locator(".finding:visible")).to_have_count(1)
        pw.expect(popup.value.locator(".finding:visible")).to_contain_text(
            "Confirm the quotation scope"
        )
        popup.value.emulate_media(media="print")
        pw.expect(popup.value.locator(".filters")).to_be_hidden()
        pw.expect(popup.value.locator(".finding:visible")).to_have_count(2)
        popup.value.close()
        page.evaluate("window.navigateWorkspace('/auto-finance-guide')")
        page.evaluate("window.navigateWorkspace('/?view=brd-validation')")
        pw.expect(page.locator("#ba-report")).to_be_visible()
        page.reload()
        pw.expect(page.locator("#ba-report")).to_be_visible()
        pw.expect(page.locator(".ba-alignment-summary")).to_contain_text("66.7%")
        pw.expect(page.locator(".ba-domain-check")).to_have_count(3)
        with page.expect_popup() as restored_popup:
            page.click("#open-ba-validation-report")
        restored_popup.value.wait_for_load_state()
        pw.expect(restored_popup.value.locator("h1")).to_have_text(
            "Business analysis review report"
        )
        restored_popup.value.close()

        pw.expect(page.locator("#ba-report")).to_be_visible()
        page.get_by_role("button", name="Edit requirements").click()
        page.fill("#description", "Changed business requirements for a new document.")
        pw.expect(page.locator("#ba-report")).to_be_hidden()
        pw.expect(workflow.locator(".agent-route-badge")).to_have_text("Ready")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        requests.clear()
        page.fill("#description", "")
        page.get_by_role("tab", name="BRD validation").click()
        page.click("#ba-review")
        pw.expect(workflow.locator(".agent-route-badge")).to_have_text("Failed")
        pw.expect(workflow.locator(".agent-route-step")).to_have_count(0)
        pw.expect(page.locator("#ba-status")).to_contain_text("at least 10 characters")
        assert not errors, errors
        browser.close()
