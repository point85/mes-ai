"""Supplier quality report browser test; set DT_CLIENT_URL to a running client."""

import os

from playwright.sync_api import Route, expect, sync_playwright


def test_supplier_quality_report_and_print() -> None:
    supplier = {
        "id": "supplier", "name": "Supplier <A>", "description": "Ingredients",
        "source_system": "local", "external_id": "SUP-1",
    }
    report = {
        "supplier": supplier, "lots_received": 2, "lots_inspected": 3,
        "failures": [{
            "inspected_at": "2026-12-03T19:00:00+00:00", "supplier_name": "Supplier <A>",
            "plan_name": "Z1.9-1", "sampling_plan_type": "Z1.9", "lot_number": "LOT-1",
            "material_name": "Material", "characteristic": "Thickness", "severity": "Major",
            "units_inspected": 21,
        }],
    }
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            if path.endswith("/health"):
                route.fulfill(json={"auth_mode": "none"})
            elif path.endswith("/suppliers/material-directory"):
                route.fulfill(json={"data": {"suppliers": [supplier], "materials": []}})
            elif path.endswith("/supplier-report/supplier"):
                route.fulfill(json={"data": report})
            else:
                route.fulfill(json={"data": []})

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(f"{os.environ.get('DT_CLIENT_URL', 'http://127.0.0.1:5173')}/suppliers")
        expect(page.get_by_role("columnheader", name="External ID")).to_have_count(0)
        expect(page.get_by_text("SUP-1", exact=True)).to_have_count(0)
        page.get_by_role("button", name="Supplier quality report for Supplier <A>").click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_contain_text("Lots received: 2; Lots inspected: 3")
        expect(dialog).not_to_contain_text("SUP-1")
        expect(dialog).not_to_contain_text("Counts cover only lots represented in inspection history.")
        row = dialog.get_by_role("row").filter(has_text="LOT-1")
        for value in ("Supplier <A>", "Z1.9-1", "Z1.9", "Material", "Thickness", "Major", "21"):
            expect(row).to_contain_text(value)
        with page.expect_popup() as popup_info:
            dialog.get_by_role("button", name="Print / Save as PDF").click()
        popup = popup_info.value
        expect(popup.get_by_text("Supplier: Supplier <A>", exact=True)).to_be_visible()
        expect(popup.get_by_text("LOT-1", exact=True)).to_be_visible()
        expect(popup.locator("body")).not_to_contain_text("SUP-1")
        expect(popup.locator("body")).not_to_contain_text("Counts cover only lots represented in inspection history.")
        assert popup.pdf(format="A4", landscape=True).startswith(b"%PDF")
        browser.close()


def test_supplier_material_filter() -> None:
    directory = {
        "suppliers": [
            {"id": "a", "name": "Supplier A", "source_system": "local"},
            {"id": "b", "name": "Supplier B", "source_system": "local"},
            {"id": "c", "name": "Supplier C", "source_system": "local"},
        ],
        "materials": [
            {"id": "m1", "name": "Coating", "code": "C1", "supplier_ids": ["a", "b"]},
            {"id": "m2", "name": "Powder", "code": "P1", "supplier_ids": ["b"]},
            {"id": "m3", "name": "Powder", "code": "P2", "supplier_ids": ["c"]},
        ],
    }
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route("**/health", lambda route: route.fulfill(json={"auth_mode": "none"}))
        page.route("**/api/v1/**", lambda route: route.fulfill(json={"data": directory}))
        page.goto(f"{os.environ.get('DT_CLIENT_URL', 'http://127.0.0.1:5173')}/suppliers")
        material_filter = page.get_by_label("Filter by material:")
        expect(material_filter).to_have_value("")
        expect(material_filter.locator("option")).to_have_count(4)
        expect(page.get_by_text("3 suppliers", exact=True)).to_be_visible()
        material_filter.select_option("m1")
        expect(page.get_by_text("2 suppliers", exact=True)).to_be_visible()
        expect(page.get_by_role("row").filter(has_text="Supplier A")).to_be_visible()
        expect(page.get_by_role("row").filter(has_text="Supplier B")).to_be_visible()
        expect(page.get_by_role("row").filter(has_text="Supplier C")).to_have_count(0)
        material_filter.select_option(label="Powder — P2")
        expect(page.get_by_text("1 supplier", exact=True)).to_be_visible()
        expect(page.get_by_role("row").filter(has_text="Supplier C")).to_be_visible()
        material_filter.select_option("")
        expect(page.get_by_text("3 suppliers", exact=True)).to_be_visible()
        browser.close()


def test_clone_supplier() -> None:
    supplier = {
        "id": "supplier", "name": "Original", "description": "Ingredients",
        "source_system": "erp", "external_id": "ERP-1",
    }
    suppliers = [supplier]
    requests = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            if path.endswith("/suppliers/material-directory"):
                route.fulfill(json={"data": {"suppliers": suppliers, "materials": []}})
            elif path.endswith("/suppliers") and route.request.method == "POST":
                body = route.request.post_data_json
                requests.append(body)
                if body["name"] == "Original":
                    route.fulfill(status=409, json={"error": {"message": "Supplier already exists"}})
                else:
                    clone = {
                        "id": "clone", "name": body["name"], "description": body["description"],
                        "source_system": "local", "external_id": "local-id",
                    }
                    suppliers.append(clone)
                    route.fulfill(status=201, json={"data": clone})
            else:
                route.fulfill(json={"data": []})

        page.route("**/health", lambda route: route.fulfill(json={"auth_mode": "none"}))
        page.route("**/api/v1/**", mock)
        page.goto(f"{os.environ.get('DT_CLIENT_URL', 'http://127.0.0.1:5173')}/suppliers")
        page.get_by_role("button", name="Clone supplier Original").click()
        expect(page.get_by_role("heading", name="Clone Supplier — Original")).to_be_visible()
        form = page.locator("form").filter(has=page.get_by_role("button", name="Clone", exact=True))
        name = form.locator("input")
        expect(name).to_have_value("Original")
        form.get_by_role("button", name="Cancel").click()
        assert requests == []

        page.get_by_role("button", name="Clone supplier Original").click()
        form.get_by_role("button", name="Clone", exact=True).click()
        expect(form.get_by_text("Supplier already exists")).to_be_visible()
        name.fill("  Copy  ")
        form.get_by_role("button", name="Clone", exact=True).click()
        expect(page.get_by_role("heading", name="Clone Supplier — Original")).to_have_count(0)
        expect(page.get_by_role("row").filter(has_text="Copy")).to_contain_text("Ingredients")
        assert requests == [
            {"name": "Original", "description": "Ingredients"},
            {"name": "Copy", "description": "Ingredients"},
        ]
        browser.close()
