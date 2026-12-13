"""Role-specific choices and navigation use the server-issued profile."""

import os
from urllib.parse import urlparse

import pytest

from app.core.roles import ROLE_LABELS, capabilities
from tests.e2e.test_mobile_navigation_browser import mobile_route


@pytest.mark.skipif(os.getenv("RUN_BROWSER_TESTS") != "1", reason="Opt-in browser check")
@pytest.mark.parametrize("role", ROLE_LABELS)
def test_role_choices_and_navigation(role):
    pw = pytest.importorskip("playwright.sync_api")
    access = capabilities(role)
    profile_requests = []

    def route(request):
        if urlparse(request.request.url).path == "/api/auth/profile":
            profile_requests.append(request.request.url)
            request.fulfill(
                json={
                    "username": "reviewer",
                    "display_name": "Role Reviewer",
                    "initials": "RR",
                    "role": role,
                    "is_admin": role == "admin",
                    "capabilities": access,
                }
            )
        else:
            mobile_route(request)

    with pw.sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", route)
        page.goto("http://localhost/")
        pw.expect(page.locator("body")).to_have_attribute("data-role", role)
        assert len(profile_requests) == 1
        pw.expect(page.locator(".topbar h1")).to_have_text("Requirements")
        pw.expect(page.locator("#stage-tab-1")).to_have_attribute("aria-selected", "true")
        expected_tabs = ["Requirements", "BRD validation", "Stories"]
        if role != "ba":
            expected_tabs += ["Test planning", "Scenarios", "Test cases"]
            if role == "non_functional_tester":
                expected_tabs.append("Test scripts")
            elif role != "functional_tester":
                expected_tabs.append("Automation packs")
            expected_tabs.append("Execution")
            if role in {"test_lead", "admin"}:
                expected_tabs.append("Test completion")
        pw.expect(page.locator(".stage-tabs [role=tab]:visible strong")).to_have_text(expected_tabs)
        pw.expect(page.locator("#stage-picker option")).to_have_text(
            [f"{i} of {len(expected_tabs)} · {title}" for i, title in enumerate(expected_tabs, 1)]
        )
        pw.expect(page.locator("#description")).to_be_visible()
        pw.expect(page.get_by_role("link", name="New Chat", exact=True)).to_have_count(0)
        pw.expect(page.locator("#profile-name")).to_have_text("Role Reviewer")
        targets = page.locator("#output-target option").evaluate_all(
            "nodes => nodes.map(n => n.value)"
        )
        assert targets == (access["generation_targets"] or ["manual"])
        assert page.get_by_role("link", name="BA Agent", exact=True).count() == 0
        if role == "ba":
            pw.expect(page).to_have_url("http://localhost/")
            pw.expect(page.locator("#description")).to_be_visible()
            pw.expect(page.locator(".workflow-navigation")).to_be_visible()
            page.locator("#stage-tab-1").click()
            pw.expect(page.locator("#description")).to_be_visible()
            page.locator("a.brand").click()
            pw.expect(page.locator("#description")).to_be_visible()
            pw.expect(page.locator("#output-target")).to_be_hidden()
            pw.expect(page.locator("#stage-tab-3")).to_be_hidden()
            pw.expect(page.locator("#review-stories")).to_be_hidden()
            page.evaluate("window.navigateWorkspace('/?view=ba-agent')")
            pw.expect(page).to_have_url("http://localhost/?view=brd-validation")
            pw.expect(page.locator("#ba-review")).to_be_visible()
        else:
            pw.expect(page.locator("#stage-tab-4")).to_be_visible()
        if access["automation_workspace"]:
            pw.expect(page.locator("#stage-tab-6")).to_be_visible()
        else:
            pw.expect(page.locator("#stage-tab-6")).to_be_hidden()
            current_url = page.url
            page.evaluate("window.navigateWorkspace('/?view=automation')")
            assert page.url == current_url
        if role == "functional_tester":
            page.get_by_role("tab", name="Execution").click()
            pw.expect(page.locator("h1")).to_have_text("Execution")
            pw.expect(page.locator("#stage-run")).to_be_hidden()
        if role == "non_functional_tester":
            assert page.locator("#manual-testing-type option").evaluate_all(
                "ns => ns.map(n=>n.value)"
            ) == ["performance", "database"]
            page.get_by_role("tab", name="Test scripts").click()
            pw.expect(page.locator(".topbar h1")).to_have_text("Test scripts")
            pw.expect(page.locator("#automation-title")).to_have_text("Test scripts")
            pw.expect(page.get_by_role("button", name="Build test scripts")).to_be_visible()
            pw.expect(
                page.locator('[data-suite-action="generate-step-definitions"]')
            ).to_be_hidden()
        if not access["test_completion"]:
            current_url = page.url
            page.evaluate("window.navigateWorkspace('/?view=test-completion')")
            assert page.url == current_url
        if role != "ba":
            page.evaluate("window.navigateWorkspace('/progress')")
            if access["automation"]:
                pw.expect(page.locator("#run-repository-bdd")).to_be_visible()
            else:
                pw.expect(page.locator("#run-repository-bdd")).to_be_hidden()
        if access["admin"]:
            page.get_by_role("button", name="Administration", exact=True).click()
            pw.expect(page.locator('a.admin-navigation[href="/admin/users"]')).to_be_visible()
        else:
            pw.expect(page.locator(".admin-navigation")).to_be_hidden()
        page.goto("http://localhost/knowledge")
        pw.expect(page.locator("body")).to_have_attribute("data-role", role)
        pw.expect(page.locator(".workflow-navigation")).to_have_count(0)
        pw.expect(page.locator(".workflow-shortcuts")).to_have_count(0)
        pw.expect(page.locator(".primary-nav")).to_be_visible()
        assert len(profile_requests) == 2  # A fresh page has one shared profile request.
        pw.expect(page.locator("#profile-name")).to_have_text("Role Reviewer")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()


@pytest.mark.skipif(os.getenv("RUN_BROWSER_TESTS") != "1", reason="Opt-in browser check")
def test_admin_can_assign_and_edit_all_roles():
    from pathlib import Path

    pw = pytest.importorskip("playwright.sync_api")
    account = {
        "username": "jane",
        "display_name": "Jane Doe",
        "first_name": "Jane",
        "last_name": "Doe",
        "role": "functional_tester",
        "enabled": True,
        "managed": True,
    }
    updates = []

    def route(request):
        path = urlparse(request.request.url).path
        if path == "/admin/users":
            request.fulfill(
                body=(Path(__file__).parents[2] / "app/static/users.html").read_bytes(),
                content_type="text/html",
            )
        elif path == "/api/auth/profile":
            request.fulfill(
                json={
                    "username": "owner",
                    "display_name": "Admin",
                    "initials": "A",
                    "role": "admin",
                    "is_admin": True,
                    "capabilities": capabilities("admin"),
                }
            )
        elif path == "/api/admin/users":
            request.fulfill(json=[account])
        elif path == "/api/admin/users/jane":
            updates.append(request.request.post_data_json)
            account.update(updates[-1])
            request.fulfill(json=account)
        else:
            mobile_route(request)

    with pw.sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.route("**/*", route)
        page.goto("http://localhost/admin/users")
        pw.expect(page.get_by_role("button", name="Edit jane")).to_be_visible()
        assert page.locator("#user-role option").evaluate_all("ns=>ns.map(n=>n.value)") == list(
            ROLE_LABELS
        )
        page.get_by_role("button", name="Edit jane").click()
        pw.expect(page.locator("#user-role")).to_have_value("functional_tester")
        page.evaluate("document.fonts.ready")
        controls = page.locator('#create-user input:not([type="radio"]), #user-role').evaluate_all(
            "nodes => nodes.map(n => n.getBoundingClientRect().height)"
        )
        assert all(height == 44 for height in controls)
        # Read both controls in the same frame while the editor scrolls into view.
        role_top, access_top = page.locator("#user-role, .account-radio-row").evaluate_all(
            "nodes => nodes.map(node => node.getBoundingClientRect().top)"
        )
        assert abs(role_top - access_top) < 1
        page.screenshot(path="/private/tmp/manage-users-aligned.png", full_page=True)
        page.select_option("#user-role", "automation_tester")
        page.get_by_role("button", name="Update user", exact=True).click()
        pw.expect(page.locator("#users-status")).to_contain_text("Existing sessions revoked")
        assert updates[0]["role"] == "automation_tester"
        pw.expect(page.locator("#users-list")).to_contain_text("Automation tester")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
