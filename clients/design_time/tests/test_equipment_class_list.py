"""Equipment class list layout and filtering browser test."""

import os

from playwright.sync_api import expect, sync_playwright


def test_equipment_class_table_layout_and_search() -> None:
    classes = [
        {"id": "mixer", "code": "MIX", "name": "Mixer", "description": "Mixing", "is_active": True},
        {"id": "oven", "code": "OVN", "name": "Oven", "description": None, "is_active": False},
    ]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("**/health", lambda route: route.fulfill(json={"auth_mode": "none"}))
        page.route("**/api/v1/**", lambda route: route.fulfill(json={"data": classes}))
        url = os.environ.get("DT_CLIENT_URL", "http://127.0.0.1:5173")
        page.goto(f"{url}/equipment-classes")

        table = page.get_by_role("table")
        expect(table.get_by_role("columnheader")).to_have_text(
            ["Code", "Name", "Description", "Active", "Actions"]
        )
        rows = table.locator("tbody tr")
        expect(rows).to_have_count(2)
        expect(rows.nth(0).locator("td")).to_have_text(["MIX", "Mixer", "Mixing", "✓", ""])
        expect(rows.nth(1).locator("td")).to_have_text(["OVN", "Oven", "—", "—", ""])
        header_box = page.get_by_role("heading", name="Equipment Classes").bounding_box()
        table_box = table.bounding_box()
        assert header_box is not None and table_box is not None
        assert abs(header_box["x"] - table_box["x"]) <= 2
        assert table_box["width"] > 1000

        search = page.get_by_placeholder("Search by name or code…")
        search.fill("ovN")
        expect(rows).to_have_count(1)
        expect(rows.first).to_contain_text("Oven")
        expect(page.get_by_text("1 class", exact=True)).to_be_visible()
        search.fill("missing")
        expect(table.get_by_text("No equipment classes found.")).to_be_visible()
        search.fill("mixer")
        rows.first.get_by_title("Edit").click()
        expect(page.get_by_role("heading", name="Edit Equipment Class")).to_be_visible()
        page.get_by_role("button", name="Cancel").click()
        rows.first.get_by_title("Clone").click()
        expect(page.get_by_role("heading", name="Clone Equipment Class — MIX")).to_be_visible()
        page.get_by_role("button", name="Cancel").click()
        rows.first.get_by_title("Properties").click()
        expect(page).to_have_url(f"{url}/equipment-classes/mixer")
        browser.close()


def test_equipment_class_empty_table() -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route("**/health", lambda route: route.fulfill(json={"auth_mode": "none"}))
        page.route("**/api/v1/**", lambda route: route.fulfill(json={"data": []}))
        url = os.environ.get("DT_CLIENT_URL", "http://127.0.0.1:5173")
        page.goto(f"{url}/equipment-classes")
        expect(page.get_by_role("table").get_by_text(
            "No equipment classes defined. Create one to get started."
        )).to_be_visible()
        browser.close()
