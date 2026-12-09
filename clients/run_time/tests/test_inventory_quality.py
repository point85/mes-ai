"""Runtime inventory quality actions; set RT_CLIENT_URL to a running test server."""

import os
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Route, expect, sync_playwright


def test_operator_quarantine_and_release() -> None:
    lot = {
        "id": "lot", "material_id": "material", "lot_number": "LOT-Q",
        "quantity_on_hand": 10, "status": "available", "tracking_method": "lot",
    }
    submitted: list[tuple[str, dict]] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            url = urlsplit(route.request.url)
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            if url.path.endswith("/health"):
                route.fulfill(json={"auth_mode": "none"})
            elif url.path.endswith("/dashboard/production-trends"):
                route.fulfill(json={"data": {"series": [], "days": 7}})
            elif url.path.endswith("/quarantine") or url.path.endswith("/release-quarantine"):
                submitted.append((url.path.rsplit("/", 1)[-1], route.request.post_data_json))
                lot["status"] = "available" if url.path.endswith("/release-quarantine") else "quarantine"
                route.fulfill(json={"data": lot})
            elif url.path.endswith("/material-lots"):
                data = [] if parse_qs(url.query).get("status") == ["shipped"] else [lot]
                route.fulfill(json={"data": data, "meta": pagination})
            elif url.path.endswith("/materials"):
                route.fulfill(json={"data": [{"id": "material", "code": "MAT", "name": "Material"}], "meta": pagination})
            else:
                route.fulfill(json={"data": [], "meta": pagination})

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(os.environ.get("RT_CLIENT_URL", "http://127.0.0.1:5200"))
        page.get_by_role("button", name="Inventory", exact=True).click()
        page.get_by_role("button", name="Inventory Items", exact=True).click()
        row = page.get_by_role("row").filter(has_text="LOT-Q")
        row.get_by_role("button", name="Quarantine", exact=True).click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_role("button", name="Execute")).to_be_disabled()
        dialog.get_by_label("Comment").fill("Damage observed")
        dialog.get_by_role("button", name="Execute").click()
        expect(dialog).to_have_count(0)
        expect(row.get_by_role("button", name="Edit", exact=True)).to_be_disabled()
        row.get_by_role("button", name="Release", exact=True).click()
        dialog.get_by_label("Comment").fill("Reviewed")
        dialog.get_by_role("button", name="Execute").click()
        expect(dialog).to_have_count(0)
        assert submitted == [
            ("quarantine", {"comment": "Damage observed"}),
            ("release-quarantine", {"comment": "Reviewed"}),
        ]
        browser.close()


def test_operations_manual_hold_and_release() -> None:
    lots = [
        {"id": "lot", "material_id": "material", "lot_number": "LOT-Q",
         "quantity_on_hand": 10, "status": "available", "tracking_method": "lot"},
        {"id": "inspection-held", "material_id": "material", "lot_number": "LOT-HELD",
         "quantity_on_hand": 5, "status": "available", "tracking_method": "lot"},
        {"id": "consumed", "material_id": "material", "lot_number": "LOT-C",
         "quantity_on_hand": 0, "status": "consumed", "tracking_method": "lot"},
    ]
    submitted: list[tuple[str, dict]] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            url = urlsplit(route.request.url)
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            if url.path.endswith("/health"):
                route.fulfill(json={"auth_mode": "none"})
            elif url.path.endswith("/dashboard/production-trends"):
                route.fulfill(json={"data": {"series": [], "days": 7}})
            elif url.path.endswith("/quarantine") or url.path.endswith("/release-quarantine"):
                submitted.append((url.path, route.request.post_data_json))
                if url.path.endswith("/release-quarantine") and sum(
                    path.endswith("/release-quarantine") for path, _ in submitted
                ) == 1:
                    route.fulfill(status=403, json={"error": {"message": "Permission 'quality.release' required"}})
                    return
                target = next(lot for lot in lots if f"/{lot['id']}/" in url.path)
                target["status"] = "available" if url.path.endswith("/release-quarantine") else "quarantine"
                route.fulfill(json={"data": target})
            elif url.path.endswith("/material-lots"):
                data = [] if parse_qs(url.query).get("status") == ["shipped"] else lots
                route.fulfill(json={"data": data, "meta": pagination})
            elif url.path.endswith("/materials"):
                route.fulfill(json={"data": [{"id": "material", "code": "MAT", "name": "Material"}], "meta": pagination})
            else:
                route.fulfill(json={"data": [], "meta": pagination})

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(os.environ.get("RT_CLIENT_URL", "http://127.0.0.1:5200"))
        page.get_by_role("button", name="Inventory", exact=True).click()
        page.get_by_role("button", name="Manual Hold", exact=True).click()
        item = page.get_by_label("Inventory Item", exact=True)
        expect(item.locator("option[value='consumed']")).to_have_count(0)
        item.select_option("lot")
        expect(page.get_by_text("From Location", exact=True)).to_have_count(0)
        expect(page.get_by_text("Quantity", exact=True)).to_have_count(0)
        submit_hold = page.get_by_role("button", name="Submit Manual Hold", exact=True)
        expect(submit_hold).to_be_disabled()
        page.get_by_label("Reason", exact=False).fill("   ")
        expect(submit_hold).to_be_disabled()
        page.get_by_label("Reason", exact=False).fill("Damage observed")
        submit_hold.click()
        expect(page.get_by_text("Manual Hold of LOT-Q completed.")).to_be_visible()
        page.get_by_role("button", name="Release", exact=True).click()
        expect(page.get_by_text("Release also overrides any active inspection hold, even if inspections are incomplete.")).to_be_visible()
        item.select_option("lot")
        page.get_by_label("Reason", exact=False).fill("Reviewed")
        page.get_by_role("button", name="Submit Release", exact=True).click()
        expect(page.get_by_text("Permission 'quality.release' required")).to_be_visible()
        expect(item).to_have_value("lot")
        page.get_by_role("button", name="Submit Release", exact=True).click()
        expect(page.get_by_text("Release of LOT-Q completed.")).to_be_visible()
        item.select_option("inspection-held")
        page.get_by_label("Reason", exact=False).fill("Inspection override")
        page.get_by_role("button", name="Submit Release", exact=True).click()
        expect(page.get_by_text("Release of LOT-HELD completed.")).to_be_visible()
        assert submitted == [
            ("/api/v1/material-lots/lot/quarantine", {"comment": "Damage observed"}),
            ("/api/v1/material-lots/lot/release-quarantine", {"comment": "Reviewed"}),
            ("/api/v1/material-lots/lot/release-quarantine", {"comment": "Reviewed"}),
            ("/api/v1/material-lots/inspection-held/release-quarantine", {"comment": "Inspection override"}),
        ]
        browser.close()
