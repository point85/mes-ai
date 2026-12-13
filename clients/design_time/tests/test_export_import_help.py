"""Export and import sidebar help browser tests."""

import os

import pytest
from playwright.sync_api import expect, sync_playwright


@pytest.mark.parametrize(
    ("topic", "section", "operation_title"),
    [
        ("Export", "How to Export", "Export Design Time Objects"),
        ("Import", "How to Import", "Import"),
    ],
)
def test_export_import_help_and_actions(topic: str, section: str, operation_title: str) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route("**/health", lambda route: route.fulfill(json={"auth_mode": "none"}))
        page.route("**/api/v1/**", lambda route: route.fulfill(json={"data": []}))
        url = os.environ.get("DT_CLIENT_URL", "http://127.0.0.1:5173")
        page.goto(f"{url}/sites")
        page.get_by_title(f"Help: {topic}").click()
        help_dialog = page.get_by_role("dialog", name=topic)
        expect(help_dialog.get_by_role("heading", name=section)).to_be_visible()
        expect(page.get_by_role("dialog")).to_have_count(1)
        help_dialog.get_by_role("button", name="Close", exact=True).click()
        expect(page.get_by_role("dialog")).to_have_count(0)

        page.locator("nav").get_by_role("button", name=topic, exact=True).click()
        operation = page.get_by_role("dialog", name=operation_title)
        expect(operation.get_by_text(operation_title, exact=True)).to_be_visible()
        browser.close()
