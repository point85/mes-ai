"""Verify the login page responds to the server's authentication mode."""

import os

import pytest
from playwright.sync_api import expect, sync_playwright


@pytest.mark.parametrize("mode", ["none", "local"])
def test_login_page_matches_auth_mode(mode: str) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route("**/health", lambda route: route.fulfill(json={"auth_mode": mode}))
        page.route("**/api/v1/**", lambda route: route.fulfill(json={"data": []}))
        url = os.environ.get("DT_CLIENT_URL", "http://127.0.0.1:5173")
        page.goto(f"{url}/login")
        if mode == "none":
            expect(page).to_have_url(f"{url}/")
            expect(page.get_by_role("button", name="Sign in")).to_have_count(0)
        else:
            expect(page.get_by_role("button", name="Sign in")).to_be_visible()
            expect(page).to_have_url(f"{url}/login")
        browser.close()
