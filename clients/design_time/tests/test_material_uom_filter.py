"""Material UoM filter browser test; set DT_CLIENT_URL to a running client."""

import os

from playwright.sync_api import Route, expect, sync_playwright


def test_material_uom_filter_preserves_selection() -> None:
    material = {
        "id": "material-1", "code": "MAT-1", "name": "Material",
        "description": None, "material_type": "raw", "uom_id": "kg",
        "uom_symbol": "kg", "shelf_life_days": 30, "tracking": "lot",
        "supplier_ids": [], "preferred_supplier_id": None,
    }
    units = [
        {"id": "kg", "symbol": "kg", "name": "Kilogram", "uom_type": "mass"},
        {"id": "g", "symbol": "g", "name": "Gram", "uom_type": "mass"},
        {"id": "m", "symbol": "m", "name": "Metre", "uom_type": "length"},
        {"id": "rate", "symbol": "kg/h", "name": "Rate", "uom_type": "rate"},
    ]
    updates: list[dict] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            if path.endswith("/health"):
                payload = {"auth_mode": "none"}
            elif path.endswith("/uom"):
                payload = {"data": units}
            elif path.endswith("/materials/material-1") and route.request.method == "PATCH":
                updates.append(route.request.post_data_json)
                payload = {"data": {**material, **updates[-1]}}
            elif path.endswith("/materials"):
                payload = {"data": [material]}
            else:
                payload = {"data": []}
            route.fulfill(json=payload)

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        url = os.environ.get("DT_CLIENT_URL", "http://127.0.0.1:5173")
        page.goto(f"{url}/uom")
        expect(page.locator("select").first.locator("option").first).to_have_text("All types")
        uom_types = page.locator("select").first.locator("option").all_text_contents()

        page.goto(f"{url}/materials")
        page.get_by_role("button", name="New Material").click()
        dialog = page.get_by_role("dialog", name="New Material")
        type_filter = dialog.get_by_label("Filter UoM by type")
        unit = dialog.get_by_label("UoM", exact=True)
        assert type_filter.locator("option").all_text_contents() == uom_types
        expect(unit.locator("option")).to_have_count(4)
        type_filter.select_option("mass")
        expect(unit.locator("option")).to_have_count(3)
        expect(unit.locator('option[value="m"]')).to_have_count(0)
        type_filter.select_option("electrical")
        expect(unit.locator("option")).to_have_count(1)
        type_filter.select_option("")
        expect(unit.locator("option")).to_have_count(4)
        dialog.get_by_role("button", name="Cancel").click()

        page.get_by_role("button", name="Edit").click()
        dialog = page.get_by_role("dialog", name="Edit Material")
        type_filter = dialog.get_by_label("Filter UoM by type")
        unit = dialog.get_by_label("UoM", exact=True)
        expect(unit).to_have_value("kg")
        type_filter.select_option("length")
        expect(unit).to_have_value("kg")
        expect(unit.locator('option[value="kg"]')).to_contain_text("current selection")
        expect(unit.locator('option[value="g"]')).to_have_count(0)
        dialog.get_by_role("button", name="Update").click()
        expect(dialog).to_have_count(0)
        assert updates[-1]["uom_id"] == "kg"

        page.get_by_role("button", name="Edit").click()
        dialog = page.get_by_role("dialog", name="Edit Material")
        type_filter = dialog.get_by_label("Filter UoM by type")
        unit = dialog.get_by_label("UoM", exact=True)
        type_filter.select_option("length")
        unit.select_option("m")
        expect(unit.locator('option[value="kg"]')).to_have_count(0)
        dialog.get_by_role("button", name="Update").click()
        expect(dialog).to_have_count(0)
        assert updates[-1]["uom_id"] == "m"
        browser.close()
