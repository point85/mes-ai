"""QA dialog browser test; set INV_CLIENT_URL to a running inventory client."""

import os

import pytest
from playwright.sync_api import Route, expect, sync_playwright


def test_two_sided_inspection_displays_estimates() -> None:
    plan = {
        "id": "variable", "name": "Fill", "characteristic": "Weight",
        "description": None, "severity": None, "plugin_id": "sampling-z19",
        "material_ids": ["material"], "limit_direction": "both", "specification_limit": None,
    }
    design = {
        "sample_size": 30, "lot_size": 800, "lot_quantity": 800, "sampling_unit_size": 1,
        "lower_limit": 98, "upper_limit": 102, "max_nonconforming": 0.0304,
        "design_token": "a" * 64, "plan": plan,
    }
    result = {
        "passed": True, "mean": 100.15, "standard_deviation": 0.7221376313561639,
        "lower_quality_index": 2.9772717923068726, "upper_quality_index": 2.5618385189617126,
        "lower_nonconforming": 0.0006098668970126566, "upper_nonconforming": 0.003373623083427846,
        "total_nonconforming": 0.003983489980440503, "max_nonconforming": 0.0304,
    }
    cycle = {"id": "cycle", "quantity": 800, "plans": [plan], "purpose": "initial", "state": "pending", "results": []}
    submitted: list[dict] = []
    starts: list[dict] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            if path.endswith("/health"):
                payload = {"auth_mode": "none"}
            elif path.endswith("/material-lots"):
                payload = {"data": [{
                    "id": "lot", "material_id": "material", "lot_number": "FILL",
                    "quantity_on_hand": 800, "status": "available", "tracking_method": "lot",
                }]}
            elif path.endswith("/materials"):
                payload = {"data": [{"id": "material", "code": "MAT", "name": "Material", "supplier_ids": []}], "meta": pagination}
            elif path.endswith("/sampling-plans"):
                payload = {"data": [plan]}
            elif "/sampling-plans/cycles/lot" in path:
                if path.endswith("/start"):
                    starts.append(route.request.post_data_json)
                    cycle.update(id="cycle-2", purpose="retest", state="pending", results=[])
                payload = {"data": {"held": cycle["state"] != "passed", "quarantined": False, "cycle": cycle}}
            elif path.endswith("/inspection-preview"):
                payload = {"data": design}
            elif path.endswith("/inspect"):
                submitted.append(route.request.post_data_json)
                cycle["state"] = "passed"
                cycle["results"].append({"plan_id": "variable", "passed": True, "result": result, "design": design})
                payload = {"data": {**design, **result}}
            else:
                payload = {"data": [], "meta": pagination}
            route.fulfill(json=payload)

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(f"{os.environ.get('INV_CLIENT_URL', 'http://127.0.0.1:5178')}/inventory")
        page.get_by_role("button", name="Find", exact=True).click()
        page.get_by_role("radio", name="Select lot FILL").click()
        page.get_by_role("button", name="QA", exact=True).click()
        expect(page.get_by_text("Lot quantity: 800 (UOM unavailable); sampling unit size: 1 (UOM unavailable).", exact=True)).to_be_visible()
        expect(page.get_by_text("Inspect 30 units.", exact=True)).to_be_visible()
        expect(page.get_by_text("Lower limit:", exact=False)).to_have_count(0)
        expect(page.get_by_text("maximum nonconforming:", exact=False)).to_have_count(0)
        readings = ["99.44"] * 15 + ["100.86"] * 15
        for index, value in enumerate(readings, start=1):
            page.get_by_role("textbox", name=f"Measurement for unit {index}", exact=True).fill(value)
        page.get_by_role("button", name="Execute", exact=True).click()
        expect(page.get_by_text("PASS", exact=True)).to_be_visible()
        expect(page.get_by_text("Estimated nonconforming:", exact=False)).to_contain_text("total 0.3983%")
        expect(page.get_by_text("maximum:", exact=False)).to_have_count(0)
        assert submitted[0]["measurements"] == [99.44] * 15 + [100.86] * 15
        assert not starts
        page.get_by_role("dialog").get_by_role("button", name="Close", exact=True).click()
        expect(page.get_by_text("Quality inspection for plan Fill failed.", exact=False)).to_have_count(0)
        page.get_by_role("button", name="QA", exact=True).click()
        expect(page.get_by_text("Cycle: retest; status: pending.")).to_be_visible()
        assert starts == [{"retest": True, "expected_cycle_id": "cycle"}]
        expect(page.get_by_role("textbox", name="Measurement for unit 1", exact=True)).to_have_value("")
        browser.close()


def test_one_sided_manual_m_inspection() -> None:
    plan = {
        "id": "variable", "name": "Purity", "characteristic": "Purity",
        "description": None, "severity": None, "plugin_id": "sampling-z19",
        "material_ids": ["material"], "limit_direction": "lower", "specification_limit": 95,
    }
    design = {
        "sample_size": 15, "lot_size": 160, "lot_quantity": 4000, "sampling_unit_size": 25,
        "method": "manual-m", "max_nonconforming": 0.0489,
        "design_token": "a" * 64, "plan": plan,
    }
    result = {
        "passed": False, "mean": 95.8, "standard_deviation": 0.65, "quality_index": 1.230769,
        "estimated_nonconforming": 0.10715511, "max_nonconforming": 0.0489,
    }
    cycle = {"id": "cycle", "quantity": 4000, "plans": [plan], "purpose": "initial", "state": "pending", "results": []}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            if path.endswith("/health"):
                payload = {"auth_mode": "none"}
            elif path.endswith("/material-lots"):
                payload = {"data": [{
                    "id": "lot", "material_id": "material", "lot_number": "RESIN",
                    "quantity_on_hand": 4000, "status": "available", "tracking_method": "lot",
                }]}
            elif path.endswith("/materials"):
                payload = {"data": [{"id": "material", "code": "MAT", "name": "Material", "supplier_ids": [], "uom_symbol": "kg"}], "meta": pagination}
            elif path.endswith("/sampling-plans"):
                payload = {"data": [plan]}
            elif "/sampling-plans/cycles/lot" in path:
                payload = {"data": {"held": True, "quarantined": cycle["state"] == "failed", "cycle": cycle}}
            elif path.endswith("/inspection-preview"):
                payload = {"data": design}
            elif path.endswith("/inspect"):
                cycle["state"] = "failed"
                cycle["results"].append({"plan_id": "variable", "passed": False, "result": result, "design": design})
                payload = {"data": {**design, **result}}
            else:
                payload = {"data": [], "meta": pagination}
            route.fulfill(json=payload)

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(f"{os.environ.get('INV_CLIENT_URL', 'http://127.0.0.1:5178')}/inventory")
        page.get_by_role("button", name="Find", exact=True).click()
        page.get_by_role("radio", name="Select lot RESIN").click()
        page.get_by_role("button", name="QA", exact=True).click()
        expect(page.get_by_text("Lot quantity: 4000 kg; sampling unit size: 25 kg.", exact=True)).to_be_visible()
        expect(page.get_by_text("Inspect 15 units.", exact=True)).to_be_visible()
        expect(page.get_by_text("Lower limit:", exact=False)).to_have_count(0)
        for index, value in enumerate(["95.15"] * 7 + ["95.8"] + ["96.45"] * 7, start=1):
            page.get_by_role("textbox", name=f"Measurement for unit {index}", exact=True).fill(value)
        page.get_by_role("button", name="Execute", exact=True).click()
        expect(page.get_by_text("FAIL", exact=True)).to_be_visible()
        expect(page.get_by_text("Estimated nonconforming:", exact=False)).to_contain_text("10.7155%")
        expect(page.get_by_text("maximum:", exact=False)).to_have_count(0)
        browser.close()


def test_attribute_inspection_details_are_compact_and_use_lot_uom() -> None:
    squeglia = {
        "id": "squeglia", "name": "SS1-SEQ-1", "characteristic": "Bolt cracks",
        "description": "Cannot find any cracks in a bolt.", "severity": "Critical",
        "plugin_id": "sampling-squeglia", "limit_direction": None, "specification_limit": None,
    }
    z14 = {**squeglia, "id": "z14", "name": "Z1.4", "plugin_id": "sampling-z14"}
    cycle = {"id": "cycle", "quantity": 1000, "plans": [squeglia, z14], "purpose": "initial", "state": "pending", "results": []}
    z14_attempts: list[int] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            if path.endswith("/health"):
                payload = {"auth_mode": "none"}
            elif path.endswith("/material-lots"):
                payload = {"data": [{"id": "lot", "material_id": "material", "lot_number": "BOLTS",
                                     "quantity_on_hand": 1000, "status": "available", "tracking_method": "lot"}]}
            elif path.endswith("/materials"):
                payload = {"data": [{"id": "material", "code": "MAT", "name": "Bolts",
                                     "supplier_ids": [], "uom_symbol": "EA"}], "meta": pagination}
            elif path.endswith("/sampling-plans"):
                payload = {"data": [{**plan, "material_ids": ["material"]} for plan in (squeglia, z14)]}
            elif "/sampling-plans/cycles/lot" in path:
                payload = {"data": {"held": True, "quarantined": False, "cycle": cycle}}
            elif path.endswith("/inspection-preview"):
                plan = z14 if "/z14/" in path else squeglia
                if plan is z14:
                    z14_attempts.append(1)
                    if len(z14_attempts) == 1:
                        route.fulfill(status=422, json={"error": {"message": "Plan unavailable"}})
                        return
                payload = {"data": {"plan": plan, "sample_size": 80, "lot_size": 1000,
                                    "lot_quantity": 1000, "sampling_unit_size": 1,
                                    "acceptance_number": 0, "rejection_number": 1, "design_token": "a" * 64}}
            else:
                payload = {"data": [], "meta": pagination}
            route.fulfill(json=payload)

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(f"{os.environ.get('INV_CLIENT_URL', 'http://127.0.0.1:5178')}/inventory")
        page.get_by_role("button", name="Find", exact=True).click()
        page.get_by_role("radio", name="Select lot BOLTS").click()
        page.get_by_role("button", name="QA", exact=True).click()
        panel = page.get_by_role("tabpanel", name="SS1-SEQ-1")
        lines = [
            panel.get_by_text("SS1-SEQ-1 — Bolt cracks (Critical)", exact=True),
            panel.get_by_text("Cannot find any cracks in a bolt.", exact=True),
            panel.get_by_text("Lot quantity: 1000 EA; sampling unit size: 1 EA.", exact=True),
            panel.get_by_text("Inspect 80 units.", exact=True),
        ]
        for line in lines:
            expect(line).to_be_visible()
        expect(panel.get_by_text("Accept at", exact=False)).to_have_count(0)
        count = panel.get_by_label("Number of nonconforming units")
        count_box = count.bounding_box()
        assert count_box is not None and 64 <= count_box["width"] <= 100
        assert count.evaluate("""element => {
            const style = getComputedStyle(element);
            const canvas = document.createElement('canvas');
            const context = canvas.getContext('2d');
            context.font = style.font;
            return element.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - 16
                >= context.measureText('9999').width;
        }""")
        count.fill("1234")
        expect(count).to_have_value("1234")
        count.fill("")
        boxes = [line.bounding_box() for line in lines]
        assert all(box is not None for box in boxes)
        assert all(abs(boxes[i + 1]["y"] - (boxes[i]["y"] + boxes[i]["height"])) < 1 for i in range(len(boxes) - 1))
        buttons = [panel.get_by_role("button", name=name, exact=True) for name in ("Execute", "Reload sampling plan", "Close")]
        button_boxes = [button.bounding_box() for button in buttons]
        assert all(box is not None for box in button_boxes)
        assert max(box["y"] for box in button_boxes) - min(box["y"] for box in button_boxes) < 1
        assert all(button_boxes[i]["x"] < button_boxes[i + 1]["x"] for i in range(len(button_boxes) - 1))
        assert button_boxes[0]["y"] > boxes[-1]["y"] + boxes[-1]["height"]
        page.get_by_role("tab", name="Z1.4", exact=True).click()
        z14_panel = page.get_by_role("tabpanel", name="Z1.4")
        expect(z14_panel.get_by_role("alert")).to_have_text("Plan unavailable")
        expect(z14_panel.get_by_role("button", name="Close", exact=True)).to_be_visible()
        z14_panel.get_by_role("button", name="Reload sampling plan").click()
        expect(z14_panel.get_by_text(
            "Lot quantity: 1000 EA; sampling unit size: 1 EA.", exact=True,
        )).to_be_visible()
        expect(z14_panel.get_by_text("Accept at", exact=False)).to_have_count(0)
        browser.close()


def test_variable_measurement_grid() -> None:
    plan = {
        "id": "variable", "name": "Z1.9-1", "characteristic": "Thickness",
        "description": None, "severity": None, "plugin_id": "sampling-z19",
        "material_ids": ["material"], "limit_direction": "lower", "specification_limit": 2,
    }
    design = {
        "sample_size": 21, "lot_size": 100, "lot_quantity": 100,
        "sampling_unit_size": 1, "acceptability_constant": 1.7607834427059494,
        "design_token": "a" * 64, "plan": plan,
    }
    attribute = {
        **plan, "id": "attribute", "name": "Z1.4-1", "plugin_id": "sampling-z14",
        "limit_direction": None, "specification_limit": None,
    }
    attribute_design = {
        **design, "plan": attribute, "sample_size": 18, "acceptance_number": 0, "rejection_number": 1,
        "design_token": "c" * 64,
    }
    submitted: list[dict] = []
    starts: list[dict] = []
    saves: list[dict] = []
    cycle = {"id": "cycle-1", "quantity": 100, "plans": [plan, attribute], "purpose": "initial", "state": "pending", "results": [], "measurement_drafts": {}}
    quarantined = False
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            nonlocal quarantined
            path = route.request.url.split("?")[0]
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            payload: dict = {"data": [], "meta": pagination}
            if path.endswith("/health"):
                payload = {"auth_mode": "none"}
            elif path.endswith("/material-lots"):
                payload = {"data": [{
                    "id": "lot", "material_id": "material", "lot_number": "120226-4",
                    "quantity_on_hand": 100, "status": "quarantine" if quarantined else "available", "tracking_method": "lot",
                }, {
                    "id": "other", "material_id": "material", "lot_number": "OTHER",
                    "quantity_on_hand": 10, "status": "available", "tracking_method": "lot",
                }]}
            elif path.endswith("/materials"):
                payload = {"data": [{
                    "id": "material", "code": "MAT", "name": "Material", "supplier_ids": [],
                }], "meta": pagination}
            elif path.endswith("/sampling-plans"):
                payload = {"data": [plan, attribute]}
            elif "/sampling-plans/cycles/lot" in path:
                if path.endswith("/start") and route.request.post_data_json.get("retest"):
                    starts.append(route.request.post_data_json)
                    cycle.update(id="cycle-2", purpose="retest", state="pending", results=[], measurement_drafts={})
                payload = {"data": {"held": cycle["state"] != "passed", "quarantined": quarantined, "cycle": cycle}}
            elif path.endswith("/inspection-preview"):
                payload = {"data": attribute_design if "/attribute/" in path else design}
            elif path.endswith("/measurement-draft"):
                body = route.request.post_data_json
                saves.append(body)
                previous = cycle["measurement_drafts"].get("variable")
                if body["expected_version"] != (previous["version"] if previous else 0):
                    route.fulfill(status=409, json={"error": {"message": "Measurements were changed in another session; reopen QA to load them"}})
                    return
                draft = {"design_token": body["design_token"], "version": body["expected_version"] + 1, "measurements": body["measurements"]}
                cycle["measurement_drafts"]["variable"] = draft
                payload = {"data": draft}
            elif path.endswith("/inspect"):
                submitted.append(route.request.post_data_json)
                payload = {"data": {**design, "passed": True}} if "/attribute/" in path else {
                    "data": {
                        **design, "passed": False, "mean": 1.049047619047619,
                        "standard_deviation": 0.6300786043177848, "quality_index": -1.509259915248227,
                    }
                }
                result = payload["data"]
                cycle["results"].append({
                    "plan_id": "attribute" if "/attribute/" in path else "variable",
                    "passed": result["passed"], "result": result,
                    "design": attribute_design if "/attribute/" in path else design,
                })
                if not result["passed"]:
                    cycle["state"] = "failed"
                    quarantined = True
            route.fulfill(json=payload)

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(f"{os.environ.get('INV_CLIENT_URL', 'http://127.0.0.1:5178')}/inventory")
        page.get_by_role("button", name="Find", exact=True).click()
        page.get_by_role("radio", name="Select lot 120226-4").click()
        page.get_by_role("button", name="QA", exact=True).click()

        expect(page.get_by_text("Inspect 21 units.", exact=True)).to_be_visible()
        expect(page.get_by_text("acceptance constant:", exact=False)).to_have_count(0)
        expect(page.get_by_text("Enter one measurement per unit", exact=False)).to_have_count(0)
        fields = page.get_by_role("textbox", name="Measurement for unit", exact=False)
        expect(fields).to_have_count(21)
        expect(fields.nth(0)).to_be_focused()
        expect(page.get_by_text("Unit 21", exact=True)).to_be_visible()
        first_row = [fields.nth(index).bounding_box() for index in range(4)]
        next_row = fields.nth(4).bounding_box()
        assert all(box is not None for box in first_row) and next_row is not None
        assert len({box["y"] for box in first_row}) == 1
        assert [box["x"] for box in first_row] == sorted(box["x"] for box in first_row)
        assert next_row["y"] > first_row[0]["y"]
        fields.nth(3).focus()
        page.keyboard.press("Tab")
        expect(fields.nth(4)).to_be_focused()

        dialog = page.get_by_role("dialog").locator(".resize")
        before = dialog.bounding_box()
        assert before is not None
        page.mouse.move(before["x"] + before["width"] - 3, before["y"] + before["height"] - 3)
        page.mouse.down()
        page.mouse.move(before["x"] + before["width"] - 253, before["y"] + before["height"] - 53, steps=10)
        page.mouse.up()
        after = dialog.bounding_box()
        assert after is not None
        assert after["width"] < before["width"] - 100
        assert after["height"] < before["height"] - 20
        narrow_first = fields.nth(0).bounding_box()
        narrow_second = fields.nth(1).bounding_box()
        narrow_third = fields.nth(2).bounding_box()
        assert narrow_first is not None and narrow_second is not None and narrow_third is not None
        assert narrow_first["y"] == narrow_second["y"] < narrow_third["y"]
        fields.nth(1).focus()
        page.keyboard.press("Tab")
        expect(fields.nth(2)).to_be_focused()
        page.mouse.move(after["x"] + after["width"] - 3, after["y"] + after["height"] - 3)
        page.mouse.down()
        page.mouse.move(after["x"] + after["width"] + 247, after["y"] + after["height"] + 47, steps=10)
        page.mouse.up()
        expanded = dialog.bounding_box()
        assert expanded is not None
        assert expanded["width"] > after["width"] + 100
        assert expanded["height"] > after["height"] + 20
        wide_fourth = fields.nth(3).bounding_box()
        wide_first = fields.nth(0).bounding_box()
        assert wide_first is not None and wide_fourth is not None
        assert wide_first["y"] == wide_fourth["y"]

        page.set_viewport_size({"width": 320, "height": 720})
        mobile = dialog.bounding_box()
        mobile_first = fields.nth(0).bounding_box()
        mobile_second = fields.nth(1).bounding_box()
        assert mobile is not None and mobile_first is not None and mobile_second is not None
        assert mobile["x"] >= 0 and mobile["x"] + mobile["width"] <= 320
        assert mobile_first["x"] == mobile_second["x"] and mobile_first["y"] < mobile_second["y"]
        page.set_viewport_size({"width": 1280, "height": 720})
        fields.nth(2).fill("2.123456789")
        page.get_by_role("button", name="Save", exact=True).click()
        expect(page.get_by_text("Measurements saved.", exact=True)).to_be_visible()
        assert saves[0]["expected_version"] == 0 and saves[0]["measurements"][2] == "2.123456789"
        assert not submitted
        design["design_token"] = "d" * 64
        page.get_by_role("button", name="Reload sampling plan", exact=True).click()
        expect(page.get_by_role("alert")).to_contain_text("Saved measurements do not match")
        design["design_token"] = "a" * 64
        page.get_by_role("button", name="Reload sampling plan", exact=True).click()
        expect(fields.nth(2)).to_have_value("2.123456789")
        page.get_by_role("dialog").get_by_role("button", name="Close", exact=True).click()
        page.get_by_role("button", name="QA", exact=True).click()
        expect(fields.nth(2)).to_have_value("2.123456789")
        expect(fields.nth(0)).to_be_focused()
        fields.nth(0).fill("2.50")
        page.get_by_role("button", name="Save", exact=True).click()
        expect(page.get_by_text("Measurements saved.", exact=True)).to_be_visible()
        assert saves[1]["expected_version"] == 1
        page.get_by_role("dialog").get_by_role("button", name="Close", exact=True).click()
        page.get_by_role("button", name="QA", exact=True).click()
        expect(fields.nth(0)).to_have_value("2.50")
        expect(fields.nth(2)).to_have_value("2.123456789")
        expect(fields.nth(1)).to_be_focused()
        assert not submitted and not starts
        cycle["measurement_drafts"]["variable"]["version"] = 3
        page.get_by_role("button", name="Save", exact=True).click()
        expect(page.get_by_role("alert")).to_contain_text("Measurements were changed in another session")
        expect(fields.nth(0)).to_have_value("2.50")
        page.get_by_role("dialog").get_by_role("button", name="Close", exact=True).click()
        page.get_by_role("button", name="QA", exact=True).click()
        expect(fields.nth(1)).to_be_focused()
        fields.nth(0).fill("")
        page.get_by_role("button", name="Execute", exact=True).click()
        expect(page.get_by_role("alert")).to_contain_text("unit 1")
        assert not submitted

        for index in range(1, 22):
            page.get_by_role("textbox", name=f"Measurement for unit {index}", exact=True).fill("2.50")
        page.get_by_role("textbox", name="Measurement for unit 21", exact=True).fill("2.5e")
        page.get_by_role("button", name="Execute", exact=True).click()
        expect(page.get_by_role("alert")).to_contain_text("unit 21")
        assert not submitted
        page.get_by_role("textbox", name="Measurement for unit 20", exact=True).fill(".123456789123")
        page.get_by_role("textbox", name="Measurement for unit 21", exact=True).fill("-1.234567890123")
        page.get_by_role("button", name="Execute", exact=True).click()
        expect(page.get_by_text("FAIL", exact=True)).to_be_visible()
        expect(page.get_by_text(
            "Mean: 1.05; sample standard deviation: 0.63; quality index: -1.51", exact=True,
        )).to_be_visible()
        expect(page.get_by_text("Quality inspection for plan Z1.9-1 failed. The lot is now quarantined.", exact=True)).to_have_count(0)
        assert submitted[0]["measurements"] == [2.5] * 19 + [0.123456789123, -1.234567890123]
        assert submitted[0]["draft_version"] == 3

        page.get_by_role("tab", name="Z1.4-1").click()
        expect(page.get_by_text("Reopen QA to prepare a re-test for this plan.")).to_be_visible()
        expect(page.get_by_role("button", name="Execute", exact=True)).to_have_count(0)
        assert not starts
        design.update(sample_size=2, design_token="b" * 64)
        page.get_by_role("dialog").get_by_role("button", name="Close", exact=True).click()
        notice = page.get_by_role("alert").filter(has_text="Quality inspection for plan Z1.9-1 failed. The lot is now quarantined.")
        expect(notice).to_be_visible()
        assert notice.bounding_box()["y"] < page.get_by_role("button", name="QA", exact=True).bounding_box()["y"]
        page.get_by_role("radio", name="Select lot OTHER").click()
        expect(notice).to_have_count(0)
        page.get_by_role("radio", name="Select lot 120226-4").click()
        expect(notice).to_have_count(0)
        page.get_by_role("button", name="QA", exact=True).click()
        expect(page.get_by_text("Cycle: retest; status: pending.")).to_be_visible()
        assert starts == [{"retest": True, "expected_cycle_id": "cycle-1"}]
        expect(page.get_by_role("button", name="Start re-test")).to_have_count(0)
        page.get_by_role("tab", name="Z1.4-1").click()
        z14_panel = page.get_by_role("tabpanel", name="Z1.4-1")
        expect(z14_panel.get_by_text("Inspect 18 units.", exact=True)).to_be_visible()
        expect(z14_panel.get_by_text("Accept at", exact=False)).to_have_count(0)
        attribute_design.update(acceptance_number=1, rejection_number=2)
        with page.expect_response("**/sampling-plans/attribute/inspection-preview") as preview:
            page.get_by_role("button", name="Reload sampling plan").click()
        assert preview.value.json()["data"]["acceptance_number"] == 1
        expect(z14_panel.get_by_text("Accept at", exact=False)).to_have_count(0)
        page.get_by_label("Number of nonconforming units").fill("1")
        page.get_by_role("button", name="Execute", exact=True).click()
        expect(page.get_by_role("tabpanel", name="Z1.4-1").get_by_text("PASS", exact=True)).to_be_visible()
        assert submitted[1]["nonconforming"] == 1
        page.get_by_role("tab", name="Z1.9-1").click()
        expect(fields).to_have_count(2)
        expect(page.get_by_role("textbox", name="Measurement for unit 1")).to_have_value("")
        expect(page.get_by_role("tabpanel", name="Z1.9-1").get_by_text("FAIL", exact=True)).to_have_count(0)
        browser.close()


@pytest.mark.parametrize("existing_cycle", [False, True])
def test_quarantined_lot_prepares_retest_on_open(existing_cycle: bool) -> None:
    lot = {
        "id": "lot", "material_id": "material", "lot_number": "LOT-Q",
        "quantity_on_hand": 10, "status": "quarantine", "tracking_method": "lot",
    }
    plan = {
        "id": "plan", "name": "Plan A", "characteristic": "Seal", "plugin_id": "sampling-z14",
        "material_ids": ["material"],
    }
    starts: list[dict] = []
    current: dict | None = {
        "id": "initial", "quantity": 10, "plans": [plan], "purpose": "initial",
        "state": "pending", "results": [],
    } if existing_cycle else None
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            nonlocal current
            path = route.request.url.split("?")[0]
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            if path.endswith("/health"):
                payload = {"auth_mode": "none"}
            elif path.endswith("/material-lots"):
                payload = {"data": [lot]}
            elif path.endswith("/sampling-plans"):
                payload = {"data": [plan]}
            elif path.endswith("/cycles/lot/start"):
                starts.append(route.request.post_data_json)
                if len(starts) == 1:
                    route.fulfill(status=403, json={"error": {"message": "Permission denied"}})
                    return
                current = {
                    "id": "retest", "quantity": 10, "plans": [plan], "purpose": "retest",
                    "state": "pending", "results": [],
                }
                payload = {"data": {"held": True, "quarantined": True, "cycle": current}}
            elif path.endswith("/cycles/lot"):
                payload = {"data": {"held": True, "quarantined": True, "cycle": current}}
            elif path.endswith("/inspection-preview"):
                payload = {"data": {
                    "plan": plan, "sample_size": 2, "lot_size": 10, "lot_quantity": 10,
                    "sampling_unit_size": 1, "acceptance_number": 0, "rejection_number": 1,
                    "design_token": "a" * 64,
                }}
            else:
                payload = {"data": [], "meta": pagination}
            route.fulfill(json=payload)

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(f"{os.environ.get('INV_CLIENT_URL', 'http://127.0.0.1:5178')}/inventory")
        page.get_by_role("button", name="Find", exact=True).click()
        page.get_by_role("radio", name="Select lot LOT-Q").click()
        for action in ("Receive", "Transfer", "Adjust"):
            expect(page.get_by_role("button", name=action, exact=True)).to_be_disabled()
        page.get_by_role("button", name="QA", exact=True).click()
        expect(page.get_by_role("dialog").get_by_role("alert")).to_have_text("Permission denied Close and reopen QA to retry.")
        expect(page.get_by_role("dialog").get_by_role("button", name="Execute", exact=True)).to_have_count(0)
        page.get_by_role("dialog").get_by_role("button", name="Close", exact=True).click()
        page.get_by_role("button", name="QA", exact=True).click()
        expect(page.get_by_text("Inspect 2 units.", exact=False)).to_be_visible()
        assert starts == [{"retest": True, "expected_cycle_id": "initial" if existing_cycle else None}] * 2
        page.get_by_role("dialog").get_by_role("button", name="Close", exact=True).click()
        page.get_by_role("button", name="QA", exact=True).click()
        expect(page.get_by_text("Inspect 2 units.", exact=False)).to_be_visible()
        assert len(starts) == 2
        browser.close()


def test_global_inspection_log() -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        record = {
            "id": "1", "inspected_at": "2026-12-03T19:00:00+00:00",
            "lot_number": "120226-4", "supplier_name": "Supplier A",
            "material_name": "Material A", "plan_name": "Z1.9-1",
            "characteristic": "Thickness", "severity": "Major", "inspector": "operator",
            "passed": False, "inputs": {"measurements": [1.01, 2.02]},
            "result": {"quality_index": -1.5}, "plan_parameters": {}, "design": {},
        }

        def mock(route: Route) -> None:
            if route.request.url.endswith("/health"):
                route.fulfill(json={"auth_mode": "none"})
            elif "cursor=1" in route.request.url:
                route.fulfill(json={"data": [{**record, "id": "2", "lot_number": "older"}],
                                    "meta": {"pagination": {"cursor": None}}})
            else:
                route.fulfill(json={"data": [record], "meta": {"pagination": {"cursor": "1"}}})

        page.route("**/health", mock)
        page.route("**/api/v1/sampling-plans/inspections**", mock)
        page.goto(f"{os.environ.get('INV_CLIENT_URL', 'http://127.0.0.1:5178')}/inspection-log")
        row = page.get_by_role("row").filter(has_text="120226-4")
        expect(row).to_contain_text("Supplier A")
        expect(row).to_contain_text("Z1.9-1")
        expect(row).to_contain_text("Material A")
        expect(row).to_contain_text("Thickness")
        expect(row).to_contain_text("Major")
        expect(row).to_contain_text("FAIL")
        row.get_by_text("View", exact=True).click()
        expect(row).to_contain_text("operator")
        expect(row).to_contain_text("2.02")
        page.get_by_role("button", name="Older").click()
        expect(page.get_by_role("row").filter(has_text="older")).to_be_visible()
        page.get_by_role("button", name="Newer").click()
        expect(page.get_by_role("row").filter(has_text="120226-4")).to_be_visible()
        browser.close()


def test_infeasible_plan_is_shown_as_automatic_pass() -> None:
    plan = {
        "id": "variable", "name": "Z1.9-1", "characteristic": "Thickness",
        "description": None, "severity": None, "plugin_id": "sampling-z19",
        "material_ids": ["material"], "limit_direction": "lower", "specification_limit": 2,
    }
    cycle = {
        "id": "cycle", "quantity": 10, "plans": [plan], "purpose": "initial", "state": "passed",
        "results": [{
            "plan_id": "variable", "passed": True, "result": {"automatic": True, "reason": "infeasible"},
            "design": {"lot_size": 10, "sample_size": 0},
        }],
    }
    starts: list[dict] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            if path.endswith("/health"):
                payload = {"auth_mode": "none"}
            elif path.endswith("/material-lots"):
                payload = {"data": [{
                    "id": "lot", "material_id": "material", "lot_number": "LOT",
                    "quantity_on_hand": 10, "status": "available", "tracking_method": "lot",
                }]}
            elif path.endswith("/sampling-plans"):
                payload = {"data": [plan]}
            elif "/sampling-plans/cycles/lot" in path:
                if path.endswith("/start"):
                    starts.append(route.request.post_data_json)
                    cycle.update(id="retest", purpose="retest")
                payload = {"data": {"held": False, "cycle": cycle}}
            else:
                payload = {"data": [], "meta": pagination}
            route.fulfill(json=payload)

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(f"{os.environ.get('INV_CLIENT_URL', 'http://127.0.0.1:5178')}/inventory")
        page.get_by_role("button", name="Find", exact=True).click()
        page.get_by_role("radio", name="Select lot LOT").click()
        page.get_by_role("button", name="QA", exact=True).click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_text("Automatically passed because the sampling plan is infeasible.")).to_be_visible()
        expect(dialog.get_by_text("Evaluated lot size: 10 units; sample size: 0.")).to_be_visible()
        expect(dialog.get_by_role("button", name="Execute", exact=True)).to_have_count(0)
        assert starts == [{"retest": True, "expected_cycle_id": "cycle"}]
        browser.close()


def test_inventory_status_filter() -> None:
    lots = [
        {"id": "available", "material_id": "material", "lot_number": "LOT-A",
         "quantity_on_hand": 10, "status": "available", "tracking_method": "lot"},
        {"id": "quarantine", "material_id": "material", "lot_number": "LOT-Q",
         "quantity_on_hand": 10, "status": "quarantine", "tracking_method": "lot"},
    ]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            if path.endswith("/health"):
                route.fulfill(json={"auth_mode": "none"})
            elif path.endswith("/material-lots"):
                route.fulfill(json={"data": lots})
            else:
                route.fulfill(json={"data": [], "meta": {"pagination": {"has_more": False, "cursor": None}}})

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(f"{os.environ.get('INV_CLIENT_URL', 'http://127.0.0.1:5178')}/inventory")
        page.get_by_label("Status", exact=True).select_option("quarantine")
        page.get_by_role("button", name="Find", exact=True).click()
        expect(page.get_by_role("radio", name="Select lot LOT-Q")).to_be_visible()
        expect(page.get_by_role("radio", name="Select lot LOT-A")).to_have_count(0)
        page.get_by_role("button", name="Clear", exact=True).click()
        expect(page.get_by_label("Status", exact=True)).to_have_value("")
        page.get_by_role("button", name="Find", exact=True).click()
        expect(page.get_by_role("radio", name="Select lot LOT-A")).to_be_visible()
        expect(page.get_by_role("radio", name="Select lot LOT-Q")).to_be_visible()
        browser.close()


@pytest.mark.parametrize("quarantined", [False, True])
def test_held_lot_has_no_release_button(quarantined: bool) -> None:
    lot = {
        "id": "held", "material_id": "material", "lot_number": "LOT-Q",
        "quantity_on_hand": 10, "status": "quarantine" if quarantined else "available", "tracking_method": "lot",
    }
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            if path.endswith("/health"):
                route.fulfill(json={"auth_mode": "none"})
            elif path.endswith("/material-lots"):
                route.fulfill(json={"data": [lot]})
            elif path.endswith("/cycles/held"):
                route.fulfill(json={"data": {"held": True, "quarantined": quarantined, "cycle": None}})
            else:
                route.fulfill(json={"data": [], "meta": pagination})

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(f"{os.environ.get('INV_CLIENT_URL', 'http://127.0.0.1:5178')}/inventory")
        page.get_by_role("button", name="Find", exact=True).click()
        page.get_by_role("radio", name="Select lot LOT-Q").click()
        expect(page.get_by_role("button", name="Release", exact=True)).to_have_count(0)
        if not quarantined:
            expect(page.get_by_text("Quality hold: inspection is required before outbound use.")).to_be_visible()
        else:
            expect(page.get_by_role("button", name="Receive", exact=True)).to_have_attribute(
                "title", "Release the quarantined lot in Runtime first",
            )
        browser.close()
