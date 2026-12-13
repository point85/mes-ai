"""Sampling-plan test dialog; set DT_CLIENT_URL to a running client."""

import os

from playwright.sync_api import Route, expect, sync_playwright


def test_clone_sampling_plans() -> None:
    common = {
        "description": "Original description", "characteristic": "Thickness", "severity": "Major",
        "material_ids": ["m1", "m2"], "sampling_unit_size": 0.125,
    }
    originals = [
        {"id": "p1", "name": "Attribute", **common, "plugin_id": "sampling-z14",
         "parameters": {"aql": 0.0123456789, "alpha": 0.05, "limiting_quality": 0.1, "beta": 0.1},
         "limit_direction": None, "specification_limit": None},
        {"id": "p2", "name": "Two-sided", **common, "plugin_id": "sampling-z19",
         "parameters": {"aql": 0.01, "sample_size": 30, "lower_limit": 0, "upper_limit": 42.5, "max_nonconforming": 0.03456789},
         "limit_direction": "both", "specification_limit": None},
        {"id": "p3", "name": "Manual", **common, "plugin_id": "sampling-z19",
         "parameters": {"method": "manual-m", "aql": 0.01, "sample_size": 15, "max_nonconforming": 0.05},
         "limit_direction": "lower", "specification_limit": 0},
        {"id": "p4", "name": "Squeglia", **common, "plugin_id": "sampling-squeglia",
         "parameters": {"limiting_quality": 0.1, "beta": 0.1},
         "limit_direction": None, "specification_limit": None},
    ]
    plans = originals.copy()
    requests = []
    plugins = [
        {"id": "sampling-z14", "is_running": True},
        {"id": "sampling-z19", "is_running": False},
        {"id": "sampling-squeglia", "is_running": True},
    ]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            if path.endswith("/plugins"):
                route.fulfill(json={"data": plugins})
            elif path.endswith("/sampling-plans") and route.request.method == "POST":
                body = route.request.post_data_json
                requests.append(body)
                if body["name"] == "Attribute":
                    route.fulfill(status=422, json={"error": {"message": "Material is no longer available"}})
                else:
                    clone = {"id": f"clone-{len(requests)}", **body}
                    plans.append(clone)
                    route.fulfill(status=201, json={"data": clone})
            elif path.endswith("/sampling-plans"):
                route.fulfill(json={"data": plans, "meta": pagination})
            else:
                route.fulfill(json={"data": [], "meta": pagination})

        page.route("**/health", lambda route: route.fulfill(json={"auth_mode": "none"}))
        page.route("**/api/v1/**", mock)
        url = f"{os.environ.get('DT_CLIENT_URL', 'http://127.0.0.1:5173')}/sampling-plans"
        page.goto(url)
        expect(page.get_by_role("button", name="Clone sampling plan Two-sided")).to_be_disabled(timeout=15000)
        plugins[1]["is_running"] = True
        page.goto(url)

        for original in originals:
            page.get_by_role("button", name=f"Clone sampling plan {original['name']}").click()
            form = page.locator("form").filter(has=page.get_by_role("button", name="Clone", exact=True))
            name = form.locator("input")
            expect(name).to_have_value(original["name"])
            if original["id"] == "p1":
                form.get_by_role("button", name="Cancel").click()
                assert requests == []
                page.get_by_role("button", name="Clone sampling plan Attribute").click()
                form.get_by_role("button", name="Clone", exact=True).click()
                expect(form.get_by_text("Material is no longer available")).to_be_visible()
            name.fill(f"  {original['name']} copy  ")
            form.get_by_role("button", name="Clone", exact=True).click()
            expect(page.get_by_role("heading", name=f"Clone Sampling Plan — {original['name']}")).to_have_count(0)
            expect(page.get_by_role("row").filter(has_text=f"{original['name']} copy")).to_be_visible()
            assert requests[-1] == {
                **{key: value for key, value in original.items() if key != "id"},
                "name": f"{original['name']} copy",
            }
        browser.close()


def test_new_plan_requires_a_running_sampling_plugin() -> None:
    plugins: list[dict] = []
    plugin_error = False
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            if path.endswith("/health"):
                route.fulfill(json={"auth_mode": "none"})
            elif path.endswith("/plugins"):
                route.fulfill(status=500 if plugin_error else 200, json={"data": plugins})
            else:
                route.fulfill(json={"data": [], "meta": pagination})

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        url = f"{os.environ.get('DT_CLIENT_URL', 'http://127.0.0.1:5173')}/sampling-plans"
        button = page.get_by_role("button", name="New Plan")
        notice = page.get_by_text("Enable a sampling plan plugin to create a new plan.")

        for plugin_list in (
            [],
            [{"id": "other-plugin", "is_running": True}],
            [{"id": "sampling-z14", "enabled": True, "is_running": False}],
        ):
            plugins[:] = plugin_list
            page.goto(url)
            expect(notice).to_be_visible()
            expect(button).to_be_disabled()

        for plugin_id in ("sampling-z14", "sampling-z19", "sampling-squeglia"):
            plugins[:] = [{"id": plugin_id, "is_running": True}]
            page.goto(url)
            expect(button).to_be_enabled()
            expect(notice).to_have_count(0)
            button.click()
            expect(page.get_by_role("heading", name="New Sampling Plan")).to_be_visible()

        plugin_error = True
        page.goto(url)
        expect(page.get_by_role("alert")).to_contain_text("Failed to load plans, materials, or plugins", timeout=15000)
        expect(button).to_be_disabled()
        browser.close()


def test_two_sided_plan_editor_saves_and_reopens() -> None:
    plans: list[dict] = []
    saved: list[dict] = []
    tested: list[dict] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            if path.endswith("/health"):
                payload = {"auth_mode": "none"}
            elif path.endswith("/plugins"):
                payload = {"data": [{"id": "sampling-z19", "is_running": True}]}
            elif path.endswith("/materials"):
                payload = {"data": [
                    {"id": "m1", "code": "M1", "name": "Steel", "material_type": "raw", "uom_symbol": "kg"},
                    {"id": "m2", "code": "M2", "name": "Liquid", "material_type": "finished", "uom_symbol": "L"},
                ], "meta": pagination}
            elif path.endswith("/sampling-plans/test-variable"):
                body = route.request.post_data_json
                tested.append(body)
                if body["limit_direction"] == "both":
                    payload = {"data": {
                        "limits": "two-sided", "sample_size": 30, "passed": body["mean"] < 101,
                        "lower_quality_index": 2.9861, "upper_quality_index": 2.5694,
                        "lower_nonconforming": 0.0005853465, "upper_nonconforming": 0.0032809543,
                        "total_nonconforming": 0.0038663008, "max_nonconforming": 0.0304,
                    }}
                elif body["parameters"].get("method") == "manual-m":
                    payload = {"data": {
                        "limits": "one-sided", "method": "manual-m", "sample_size": 15, "passed": False,
                        "quality_index": 1.230769, "estimated_nonconforming": 0.10715511, "max_nonconforming": 0.0489,
                        "producer_risk": 0.0685683306,
                    }}
                else:
                    payload = {"data": {
                        "limits": "one-sided", "sample_size": 21, "passed": True, "lot_size": 400,
                        "quality_index": 2.0, "acceptability_constant": 1.5,
                    }}
            elif (path.endswith("/sampling-plans") and route.request.method == "POST") or (
                path.endswith("/sampling-plans/p1") and route.request.method == "PUT"
            ):
                saved.append(route.request.post_data_json)
                plans[:] = [{"id": "p1", **saved[-1]}]
                payload = {"data": plans[0]}
            elif path.endswith("/sampling-plans"):
                payload = {"data": plans, "meta": pagination}
            else:
                payload = {"data": [], "meta": pagination}
            route.fulfill(json=payload)

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(f"{os.environ.get('DT_CLIENT_URL', 'http://127.0.0.1:5173')}/sampling-plans")
        notes = [
            "Use the same measurement UOM for specification limits and readings. It may differ from the lot UOM and is not stored or converted.",
            "All materials assigned to this plan must use the same UoM.",
            "Percentages are rounded for display; full precision is retained until edited.",
        ]
        page.get_by_title("Help: Sampling Plans").click()
        help_dialog = page.get_by_role("dialog", name="Sampling Plans")
        expect(help_dialog.get_by_role("heading", name="Notes")).to_be_visible()
        for note in notes:
            expect(help_dialog.get_by_text(note, exact=True)).to_be_visible()
        help_dialog.get_by_role("button", name="Close", exact=True).click()
        page.get_by_role("button", name="New Plan").click()
        plan = page.get_by_role("dialog", name="New Sampling Plan")
        plan.get_by_label("Name", exact=True).fill("Fill weight")
        panel = plan.get_by_role("heading", name="New Sampling Plan").locator("xpath=../..")
        initial = panel.bounding_box()
        assert initial is not None
        page.mouse.move(initial["x"] + initial["width"] - 3, initial["y"] + initial["height"] - 3)
        page.mouse.down()
        page.mouse.move(initial["x"] + initial["width"] - 83, initial["y"] + initial["height"] - 73, steps=8)
        page.mouse.up()
        resized = panel.bounding_box()
        assert resized is not None
        assert resized["width"] < initial["width"] - 50 and resized["height"] < initial["height"] - 40
        expect(plan.get_by_label("Name", exact=True)).to_have_value("Fill weight")
        page.mouse.move(resized["x"] + resized["width"] - 3, resized["y"] + resized["height"] - 3)
        page.mouse.down()
        page.mouse.move(resized["x"] + resized["width"] + 57, resized["y"] + resized["height"] + 37, steps=8)
        page.mouse.up()
        enlarged = panel.bounding_box()
        assert enlarged is not None
        assert enlarged["width"] > resized["width"] + 30 and enlarged["height"] > resized["height"] + 20
        plan.get_by_label("Characteristic", exact=True).fill("Weight")
        plan.get_by_label("Sampling plan", exact=False).select_option("sampling-z19")
        for note in notes:
            expect(plan.get_by_text(note, exact=True)).to_have_count(0)
        plan.get_by_label("Sampling unit size", exact=False).fill("1")
        lower_check = plan.get_by_role("checkbox", name="Enable lower specification limit")
        upper_check = plan.get_by_role("checkbox", name="Enable upper specification limit")
        lower_input = plan.get_by_label("Lower specification limit (measurement UOM)", exact=True)
        upper_input = plan.get_by_label("Upper specification limit (measurement UOM)", exact=True)
        expect(lower_check).not_to_be_checked()
        expect(upper_check).not_to_be_checked()
        expect(lower_input).to_be_disabled()
        expect(upper_input).to_be_disabled()
        test_button = plan.get_by_role("button", name="Test", exact=True)
        expect(test_button).to_be_disabled()
        method = plan.get_by_label("One-sided plan method")
        method.hover()
        method_help = method.get_attribute("title") or ""
        assert "Risk-based acceptance constant" in method_help and "Manual sample size and M" in method_help
        assert "both limits" in method_help and "not certified" in method_help
        expect(method).to_have_attribute("aria-describedby", "one-sided-method-help")
        assert plan.locator("#one-sided-method-help").text_content() == method_help
        for label in ("AQL", "Limiting quality", "Alpha", "Beta", "Max nonconforming"):
            field = plan.get_by_label(label, exact=True)
            label_box = field.locator("xpath=ancestor::label").locator("span").first.bounding_box()
            input_box = field.bounding_box()
            assert label_box is not None and input_box is not None
            assert abs(input_box["y"] - (label_box["y"] + label_box["height"])) < 1
        for labels in (
            ("Sampling plan", "One-sided plan method"), ("Name", "Description"),
            ("Characteristic", "Severity"), ("Sampling unit size (lot UOM)", "Sample size (sampling units)"),
            ("AQL", "Alpha", "Limiting quality", "Beta", "Max nonconforming"),
        ):
            boxes = [plan.get_by_label(label, exact=label not in ("Sampling plan", "One-sided plan method", "Severity")).bounding_box() for label in labels]
            assert all(box is not None for box in boxes)
            assert max(box["y"] for box in boxes) - min(box["y"] for box in boxes) < 1
            assert all(boxes[i]["x"] < boxes[i + 1]["x"] for i in range(len(boxes) - 1))
        expect(plan.get_by_label("Sample size (sampling units)", exact=True)).to_be_disabled()
        expect(plan.get_by_label("Max nonconforming", exact=True)).to_be_disabled()
        plan.get_by_label("Limiting quality", exact=True).fill("12")
        plan.get_by_label("Alpha", exact=True).fill("6")
        plan.get_by_label("Beta", exact=True).fill("7")
        plan.get_by_role("button", name="Create", exact=True).click()
        expect(plan.get_by_role("alert")).to_have_text("Select at least one specification limit.")
        lower_check.check()
        expect(lower_input).to_be_enabled()
        expect(upper_input).to_be_disabled()
        expect(test_button).to_be_disabled()
        lower_input.fill("0")
        expect(test_button).to_be_enabled()
        lower_input.fill("")
        expect(test_button).to_be_disabled()
        lower_check.uncheck()
        upper_check.check()
        expect(test_button).to_be_disabled()
        upper_input.fill("-1")
        expect(test_button).to_be_enabled()
        lower_check.check()
        expect(test_button).to_be_disabled()
        lower_input.fill("0")
        expect(test_button).to_be_disabled()
        upper_input.fill("2")
        expect(test_button).to_be_enabled()
        upper_check.uncheck()
        expect(plan.get_by_label("Limiting quality", exact=True)).to_have_value("12.00")
        expect(plan.get_by_label("Alpha", exact=True)).to_have_value("6.00")
        expect(plan.get_by_label("Beta", exact=True)).to_have_value("7.00")
        lower_input.fill("98")
        upper_check.check()
        upper_input.fill("102")
        expect(upper_input).to_be_enabled()
        expect(plan.get_by_label("One-sided plan method")).to_be_disabled()
        expect(method.locator("xpath=ancestor::label")).to_have_attribute("title", method_help)
        for label in ("Limiting quality", "Alpha", "Beta"):
            expect(plan.get_by_label(label, exact=True)).to_have_count(0)
        expect(plan.get_by_label("AQL", exact=True)).to_have_attribute("title", "AQL is recorded for reference only; it does not determine the sample size or M in this custom two-sided plan. Enter a percentage.")
        expect(plan.get_by_label("Sample size (sampling units)", exact=True)).to_be_visible()
        expect(plan.get_by_label("Sample size (sampling units)", exact=True)).to_be_enabled()
        max_input = plan.get_by_label("Max nonconforming", exact=True)
        max_input.hover()
        help_text = max_input.get_attribute("title") or ""
        assert "at or below" in help_text and "percentage" in help_text
        assert help_text.split(". ")[0].endswith(" (M)")
        assert plan.locator("#plan-max-nonconforming-help").text_content() == help_text
        expect(max_input).to_have_attribute("aria-describedby", "plan-max-nonconforming-help")
        for width in (1280, 500):
            page.set_viewport_size({"width": width, "height": 720})
            sample_box = plan.get_by_label("Sample size (sampling units)", exact=True).bounding_box()
            unit_box = plan.get_by_label("Sampling unit size (lot UOM)", exact=True).bounding_box()
            assert sample_box is not None and unit_box is not None
            assert abs(sample_box["y"] - unit_box["y"]) < 1 and sample_box["x"] > unit_box["x"]
            if width == 1280:
                aql_box = plan.get_by_label("AQL", exact=True).bounding_box()
                max_box = plan.get_by_label("Max nonconforming", exact=True).bounding_box()
                assert aql_box is not None and max_box is not None
                assert abs(aql_box["y"] - max_box["y"]) < 1 and max_box["x"] > aql_box["x"]
        page.set_viewport_size({"width": 1280, "height": 720})
        expect(plan.get_by_label("Lower specification limit (measurement UOM)", exact=True)).to_be_visible()
        expect(plan.get_by_label("Upper specification limit (measurement UOM)", exact=True)).to_be_visible()
        plan.get_by_role("button", name="Test", exact=True).click()
        test = page.get_by_role("dialog", name="Test Variable Sampling Plan")
        expect(test.get_by_label("Lot size")).to_have_count(0)
        expect(test.get_by_label("Sample mean (measurement UOM)", exact=True)).to_be_visible()
        expect(test.get_by_label("Sample standard deviation (measurement UOM)", exact=True)).to_be_visible()
        test.get_by_label("Sample mean").fill("100.15")
        test.get_by_label("Sample standard deviation").fill("0.72")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("alert")).to_have_text("Enter the AQL and maximum nonconforming percentages")
        assert not tested
        test.get_by_role("button", name="Close", exact=True).click()
        plan.get_by_role("checkbox", name="M1 — Steel").check()
        expect(plan.get_by_label("Lower specification limit (measurement UOM)", exact=True)).to_be_visible()
        expect(plan.get_by_label("Upper specification limit (measurement UOM)", exact=True)).to_be_visible()
        plan.get_by_role("button", name="Test", exact=True).click()
        expect(test.get_by_label("Sample mean (measurement UOM)", exact=True)).to_be_visible()
        expect(test.get_by_label("Sample standard deviation (measurement UOM)", exact=True)).to_be_visible()
        test.get_by_role("button", name="Close", exact=True).click()
        plan.get_by_label("Filter by type:").select_option("finished")
        plan.get_by_role("checkbox", name="M2 — Liquid").check()
        plan.get_by_label("Filter by type:").select_option("raw")
        plan.get_by_role("checkbox", name="M1 — Steel").uncheck()
        expect(plan.get_by_label("Lower specification limit (measurement UOM)", exact=True)).to_be_visible()
        expect(plan.get_by_label("Upper specification limit (measurement UOM)", exact=True)).to_be_visible()
        plan.get_by_label("Filter by type:").select_option("finished")
        plan.get_by_role("checkbox", name="M2 — Liquid").uncheck()
        expect(plan.get_by_label("Lower specification limit (measurement UOM)", exact=True)).to_be_visible()
        plan.get_by_role("checkbox", name="M2 — Liquid").check()
        lower_input.fill("102")
        upper_input.fill("98")
        expect(test_button).to_be_disabled()
        plan.get_by_label("Sample size (sampling units)", exact=True).fill("30")
        plan.get_by_label("Max nonconforming", exact=True).fill("3.04")
        plan.get_by_role("button", name="Create", exact=True).click()
        expect(plan.get_by_role("alert")).to_have_text("Lower specification limit must be less than upper specification limit")
        assert not saved
        lower_input.fill("98")
        upper_input.fill("102")
        plan.get_by_role("button", name="Test", exact=True).click()
        expect(test.get_by_label("Sample mean (measurement UOM)", exact=True)).to_be_visible()
        expect(test.get_by_label("Sample standard deviation (measurement UOM)", exact=True)).to_be_visible()
        test.get_by_label("Sample mean").fill("100.15")
        test.get_by_label("Sample standard deviation").fill("0")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("alert")).to_have_text("Enter a positive, finite sample standard deviation.")
        test.get_by_label("Sample standard deviation").fill("0.72")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("status")).to_contain_text("PASS")
        expect(test.get_by_role("status")).to_contain_text("total 0.3866%")
        expect(test.get_by_role("status")).not_to_contain_text("alpha")
        assert tested[-1]["parameters"]["sample_size"] == 30
        assert tested[-1]["parameters"]["max_nonconforming"] == 0.0304
        assert tested[-1]["mean"] == 100.15 and tested[-1]["standard_deviation"] == 0.72
        assert "lot_quantity" not in tested[-1] and not saved
        test.get_by_label("Sample mean").fill("101.9")
        expect(test.get_by_role("status")).to_have_count(0)
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("status")).to_contain_text("FAIL")
        test.get_by_role("button", name="Close", exact=True).click()
        plan.get_by_role("button", name="Create", exact=True).click()
        expect(plan).to_have_count(0)
        assert saved[-1]["parameters"] == {
            "aql": 0.01, "sample_size": 30, "lower_limit": 98,
            "upper_limit": 102, "max_nonconforming": 0.0304,
        }
        assert saved[-1]["limit_direction"] == "both" and saved[-1]["specification_limit"] is None
        page.get_by_role("button", name="Edit").click()
        plan = page.get_by_role("dialog", name="Edit Sampling Plan")
        lower_check = plan.get_by_role("checkbox", name="Enable lower specification limit")
        upper_check = plan.get_by_role("checkbox", name="Enable upper specification limit")
        lower_input = plan.get_by_label("Lower specification limit (measurement UOM)", exact=True)
        upper_input = plan.get_by_label("Upper specification limit (measurement UOM)", exact=True)
        expect(lower_check).to_be_checked()
        expect(upper_check).to_be_checked()
        expect(lower_input).to_have_value("98")
        expect(upper_input).to_have_value("102")
        expect(plan.get_by_label("Sample size (sampling units)", exact=True)).to_have_value("30")
        expect(plan.get_by_label("Max nonconforming", exact=True)).to_have_value("3.04")
        expect(plan.get_by_label("Upper specification limit (measurement UOM)", exact=True)).to_be_visible()
        lower_check.uncheck()
        expect(lower_input).to_be_disabled()
        expect(upper_input).to_have_value("102")
        expect(plan.get_by_label("One-sided plan method")).to_be_enabled()
        expect(plan.get_by_label("Upper specification limit (measurement UOM)", exact=True)).to_be_visible()
        expect(plan.get_by_label("Alpha", exact=True)).to_be_visible()
        expect(plan.get_by_label("Limiting quality", exact=True)).to_have_value("10.00")
        expect(plan.get_by_label("Beta", exact=True)).to_have_value("10.00")
        plan.get_by_label("Upper specification limit (measurement UOM)", exact=True).fill("102")
        plan.get_by_role("button", name="Test", exact=True).click()
        expect(test.get_by_label("Sample mean (measurement UOM)", exact=True)).to_be_visible()
        expect(test.get_by_label("Sample standard deviation (measurement UOM)", exact=True)).to_be_visible()
        expect(test.get_by_label("Sampling unit size")).to_have_value("1")
        test.get_by_label("Lot size").fill("800")
        test.get_by_label("Sampling unit size").fill("2")
        test.get_by_label("Sample mean").fill("100")
        test.get_by_label("Sample standard deviation").fill("1")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("status")).to_contain_text("PASS")
        expect(test.get_by_role("status")).to_contain_text("Lot size: 400 sampling units")
        assert tested[-1]["lot_quantity"] == 800 and tested[-1]["sampling_unit_size"] == 2
        test.get_by_role("button", name="Close", exact=True).click()
        expect(plan.get_by_label("Sampling unit size", exact=False)).to_have_value("1")
        assert len(saved) == 1
        plan.get_by_role("button", name="Save", exact=True).click()
        expect(plan).to_have_count(0)
        assert saved[-1]["limit_direction"] == "upper" and saved[-1]["specification_limit"] == 102
        page.get_by_role("button", name="Edit").click()
        plan = page.get_by_role("dialog", name="Edit Sampling Plan")
        lower_check = plan.get_by_role("checkbox", name="Enable lower specification limit")
        upper_check = plan.get_by_role("checkbox", name="Enable upper specification limit")
        lower_input = plan.get_by_label("Lower specification limit (measurement UOM)", exact=True)
        upper_input = plan.get_by_label("Upper specification limit (measurement UOM)", exact=True)
        expect(lower_check).not_to_be_checked()
        expect(upper_check).to_be_checked()
        expect(upper_input).to_have_value("102")
        expect(lower_input).to_be_disabled()
        upper_check.uncheck()
        lower_check.check()
        plan.get_by_label("One-sided plan method").select_option("manual-m")
        for label in ("Limiting quality", "Alpha", "Beta"):
            expect(plan.get_by_label(label, exact=True)).to_have_count(0)
        aql_box = plan.get_by_label("AQL", exact=True).bounding_box()
        max_box = plan.get_by_label("Max nonconforming", exact=True).bounding_box()
        assert aql_box is not None and max_box is not None
        assert abs(aql_box["y"] - max_box["y"]) < 1 and max_box["x"] > aql_box["x"]
        plan.get_by_label("AQL", exact=True).fill("1.5")
        plan.get_by_label("Lower specification limit (measurement UOM)", exact=True).fill("95")
        plan.get_by_label("Sample size (sampling units)", exact=True).fill("15")
        plan.get_by_label("Max nonconforming", exact=True).fill("4.89")
        plan.get_by_role("button", name="Test", exact=True).click()
        expect(test.get_by_label("Lot size")).to_have_count(0)
        test.get_by_label("Sample mean").fill("95.8")
        test.get_by_label("Sample standard deviation").fill("0.65")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("status")).to_contain_text("FAIL")
        expect(test.get_by_role("status")).to_contain_text("estimated nonconforming: 10.7155%; maximum: 4.8900%")
        expect(test.get_by_role("status")).to_contain_text("Estimated alpha (producer risk at AQL): 6.8568%")
        assert tested[-1]["parameters"] == {"method": "manual-m", "aql": 0.015, "sample_size": 15, "max_nonconforming": 0.0489}
        assert "lot_quantity" not in tested[-1]
        test.get_by_role("button", name="Close", exact=True).click()
        plan.get_by_role("button", name="Save", exact=True).click()
        expect(plan).to_have_count(0)
        assert saved[-1]["parameters"] == tested[-1]["parameters"]
        page.get_by_role("button", name="Edit").click()
        plan = page.get_by_role("dialog", name="Edit Sampling Plan")
        expect(plan.get_by_label("One-sided plan method")).to_have_value("manual-m")
        expect(lower_check).to_be_checked()
        expect(upper_check).not_to_be_checked()
        expect(lower_input).to_have_value("95")
        expect(upper_input).to_be_disabled()
        expect(plan.get_by_label("Sample size (sampling units)", exact=True)).to_have_value("15")
        expect(plan.get_by_label("Max nonconforming", exact=True)).to_have_value("4.89")
        method = plan.get_by_label("One-sided plan method")
        method.select_option("risk")
        sample = plan.get_by_label("Sample size (sampling units)", exact=True)
        expect(sample).to_be_disabled()
        expect(sample).to_have_value("")
        expect(plan.get_by_label("Max nonconforming", exact=True)).to_be_disabled()
        panel = plan.get_by_role("heading", name="Edit Sampling Plan").locator("xpath=../..")
        box = panel.bounding_box()
        assert box is not None
        page.mouse.move(box["x"] + box["width"] - 3, box["y"] + box["height"] - 3)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] - 400, box["y"] + box["height"] - 3, steps=8)
        page.mouse.up()
        assert panel.evaluate("(element) => element.scrollWidth <= element.clientWidth")
        method.select_option("manual-m")
        expect(sample).to_be_enabled()
        expect(sample).to_have_value("15")
        expect(plan.get_by_label("Max nonconforming", exact=True)).to_have_value("4.89")
        browser.close()


def test_sampling_unit_label_is_independent_of_selected_materials() -> None:
    materials = [
        {"id": "m1", "code": "M1", "name": "Steel", "material_type": "raw", "uom_symbol": "kg"},
        {"id": "m2", "code": "M2", "name": "Shaft", "material_type": "finished", "uom_symbol": "ea"},
    ]
    saved_plan = {
        "id": "p1", "name": "Existing", "description": None, "characteristic": "Threads",
        "severity": None, "plugin_id": "sampling-z14", "parameters": {
            "limiting_quality": 0.1, "beta": 0.1, "aql": 0.01, "alpha": 0.05,
        }, "material_ids": ["m2"], "sampling_unit_size": 1,
        "limit_direction": None, "specification_limit": None,
    }
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            if path.endswith("/health"):
                payload = {"auth_mode": "none"}
            elif path.endswith("/materials"):
                payload = {"data": materials, "meta": pagination}
            elif path.endswith("/sampling-plans"):
                payload = {"data": [saved_plan], "meta": pagination}
            elif path.endswith("/plugins"):
                payload = {"data": [{"id": "sampling-z14", "is_running": True}]}
            else:
                payload = {"data": [], "meta": pagination}
            route.fulfill(json=payload)

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(f"{os.environ.get('DT_CLIENT_URL', 'http://127.0.0.1:5173')}/sampling-plans")
        page.get_by_role("button", name="New Plan").click()
        plan = page.get_by_role("dialog", name="New Sampling Plan")
        expect(plan.get_by_label("Sampling unit size (lot UOM)", exact=True)).to_be_visible()
        plan.get_by_role("checkbox", name="M1 — Steel").check()
        expect(plan.get_by_label("Sampling unit size (lot UOM)", exact=True)).to_be_visible()
        plan.get_by_label("Filter by type:").select_option("finished")
        expect(plan.get_by_label("Sampling unit size (lot UOM)", exact=True)).to_be_visible()
        plan.get_by_role("checkbox", name="M2 — Shaft").check()
        plan.get_by_label("Filter by type:").select_option("raw")
        plan.get_by_role("checkbox", name="M1 — Steel").uncheck()
        expect(plan.get_by_label("Sampling unit size (lot UOM)", exact=True)).to_be_visible()
        plan.get_by_label("Filter by type:").select_option("finished")
        plan.get_by_role("checkbox", name="M2 — Shaft").uncheck()
        expect(plan.get_by_label("Sampling unit size (lot UOM)", exact=True)).to_be_visible()
        plan.get_by_role("button", name="Cancel", exact=True).click()

        page.get_by_role("button", name="Edit").click()
        plan = page.get_by_role("dialog", name="Edit Sampling Plan")
        expect(plan.get_by_label("Sampling unit size (lot UOM)", exact=True)).to_be_visible()
        browser.close()


def test_sampling_plan_risks_are_copied_only_after_success() -> None:
    requests: list[dict] = []
    suggestions: list[dict] = []
    saved_requests: list[dict] = []
    saved_plans: list[dict] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def mock(route: Route) -> None:
            path = route.request.url.split("?")[0]
            pagination = {"pagination": {"has_more": False, "cursor": None}}
            if path.endswith("/health"):
                payload = {"auth_mode": "none"}
            elif path.endswith("/plugins"):
                payload = {"data": [{"id": name, "is_running": True} for name in (
                    "sampling-z14", "sampling-z19", "sampling-squeglia",
                )]}
            elif path.endswith("/sampling-plans/test-zero-acceptance"):
                body = route.request.post_data_json
                suggestions.append(body)
                if body["lot_quantity"] == 2:
                    route.fulfill(status=422, json={"error": {"message": "No feasible sampling plan"}})
                    return
                payload = {"data": {"sample_size": 32}}
            elif path.endswith("/sampling-plans/test"):
                body = route.request.post_data_json
                requests.append(body)
                if body["plugin_id"] == "sampling-squeglia" and body["lot_quantity"] == 2222:
                    route.fulfill(status=422, json={"error": {"message": "Unable to verify plan"}})
                    return
                if body["rejection_number"] != body["acceptance_number"] + 1:
                    route.fulfill(status=422, json={"error": {
                        "message": "Request validation failed",
                        "details": {"errors": [{"msg": "Value error, Invalid rejection number"}]},
                    }})
                    return
                result = {"lot_size": 1000, "limiting_quality": 0.1, "beta": 0.03530625848113773}
                if body["plugin_id"] == "sampling-z14":
                    result["alpha"] = 0.03259037355683037
                else:
                    result["beta"] = 0.9 ** body["sample_size"]
                payload = {"data": result}
            elif path.endswith("/sampling-plans") and route.request.method == "POST":
                body = route.request.post_data_json
                saved_requests.append(body)
                saved_plans[:] = [{"id": "plan-1", **body}]
                payload = {"data": saved_plans[0]}
            elif path.endswith("/sampling-plans/plan-1") and route.request.method == "PUT":
                body = route.request.post_data_json
                saved_requests.append(body)
                saved_plans[:] = [{"id": "plan-1", **body}]
                payload = {"data": saved_plans[0]}
            elif path.endswith("/sampling-plans"):
                payload = {"data": saved_plans, "meta": pagination}
            else:
                payload = {"data": [], "meta": pagination}
            route.fulfill(json=payload)

        page.route("**/health", mock)
        page.route("**/api/v1/**", mock)
        page.goto(f"{os.environ.get('DT_CLIENT_URL', 'http://127.0.0.1:5173')}/sampling-plans")
        page.get_by_role("button", name="New Plan").click()
        plan = page.get_by_role("dialog", name="New Sampling Plan")
        for labels in (("Name", "Description"), ("Characteristic", "Severity")):
            boxes = [plan.get_by_label(label, exact=label != "Severity").bounding_box() for label in labels]
            assert all(box is not None for box in boxes)
            assert abs(boxes[0]["y"] - boxes[1]["y"]) < 1 and boxes[0]["x"] < boxes[1]["x"]
        plan.get_by_label("Name", exact=True).fill("Draft")
        plan.get_by_label("Description", exact=True).fill("Draft description")
        expect(plan.get_by_role("button", name="Test", exact=True)).to_be_disabled()
        expect(plan.get_by_role("button", name="Create", exact=True)).to_be_disabled()
        plan.get_by_label("Sampling plan", exact=False).select_option("sampling-z14")
        expect(plan.get_by_label("Name", exact=True)).to_have_value("Draft")
        expect(plan.get_by_label("Description", exact=True)).to_have_value("Draft description")
        expect(plan.get_by_label("One-sided plan method")).to_have_count(0)
        expect(plan.get_by_role("checkbox", name="Enable lower specification limit")).to_have_count(0)
        expect(plan.get_by_label("Max nonconforming", exact=True)).to_have_count(0)
        for labels in (
            ("Name", "Description"), ("Characteristic", "Severity"),
            ("AQL", "Alpha", "Limiting quality", "Beta"),
        ):
            boxes = [plan.get_by_label(label, exact=label != "Severity").bounding_box() for label in labels]
            assert all(box is not None for box in boxes)
            assert max(box["y"] for box in boxes) - min(box["y"] for box in boxes) < 1
            assert all(boxes[i]["x"] < boxes[i + 1]["x"] for i in range(len(boxes) - 1))
        expect(plan.get_by_label("Sample size (sampling units)", exact=True)).to_have_count(0)
        expect(plan.get_by_role("button", name="Test", exact=True)).to_be_enabled()
        expect(plan.get_by_label("AQL", exact=True)).to_have_value("1.00")
        expect(plan.get_by_label("Limiting quality", exact=True)).to_have_value("10.00")
        expect(plan.get_by_label("Alpha", exact=True)).to_have_value("5.00")
        expect(plan.get_by_label("Beta", exact=True)).to_have_value("10.00")
        for field, meaning in (
            ("AQL", "producer-risk reference"),
            ("Limiting quality", "consumer-risk reference"),
            ("Alpha", "rejecting a lot at the AQL"),
            ("Beta", "accepting a lot at the limiting quality"),
        ):
            risk_input = plan.get_by_label(field, exact=True)
            expect(risk_input.locator("xpath=ancestor::label")).to_contain_text(field)
            risk_input.hover()
            assert meaning in (risk_input.get_attribute("title") or "")
            description_id = risk_input.get_attribute("aria-describedby")
            assert description_id and meaning in (plan.locator(f"#{description_id}").text_content() or "")
        plan.get_by_label("Sampling unit size", exact=False).fill("1")
        plan.get_by_label("AQL", exact=True).fill("1.5")
        aql_help = plan.get_by_label("AQL", exact=True).get_attribute("title")
        plan.get_by_label("Limiting quality", exact=True).fill("")
        plan.get_by_role("button", name="Test", exact=True).click()
        test = page.get_by_role("dialog", name="Test Sampling Plan")
        test.get_by_label("Lot size").fill("1000")
        test.get_by_label("Sample size").fill("80")
        test.get_by_label("Acceptance number").fill("3")
        test.get_by_label("Rejection number").fill("4")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("alert")).to_have_text("Enter the AQL and limiting quality percentages")
        assert not requests
        test.get_by_role("button", name="Cancel", exact=True).click()
        plan.get_by_label("Limiting quality", exact=True).fill("10")
        plan.get_by_label("Sampling unit size", exact=False).fill("")
        plan.get_by_role("button", name="Test", exact=True).click()
        expect(test.get_by_label("Sampling unit size")).to_have_count(0)
        test.get_by_label("Lot size").fill("2000")
        test.get_by_label("Sample size").fill("80")
        test.get_by_label("Acceptance number").fill("3")
        test.get_by_label("Rejection number").fill("4")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("alert")).to_have_text("Enter a positive sampling unit size in the sampling plan editor.")
        assert not requests
        test.get_by_role("button", name="Cancel", exact=True).click()
        plan.get_by_label("Sampling unit size", exact=False).fill("2")
        plan.get_by_role("button", name="Test", exact=True).click()
        test = page.get_by_role("dialog", name="Test Sampling Plan")
        expect(test.get_by_label("Sampling unit size")).to_have_count(0)
        expect(test.get_by_label("AQL")).to_have_value("1.50")
        expect(test.get_by_label("AQL")).to_have_attribute("title", aql_help)
        expect(test.get_by_role("button", name="Save", exact=True)).to_be_disabled()
        test.get_by_label("Lot size").fill("2000")
        test.get_by_label("AQL").fill("1.5")
        test.get_by_label("Sample size").fill("80")
        test.get_by_label("Acceptance number").fill("3")
        test.get_by_label("Rejection number").fill("5")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("alert")).to_have_text("Invalid rejection number")
        test.get_by_label("Rejection number").fill("4")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("status")).to_contain_text("Verified for 1000 sampling units")
        expect(test.get_by_role("status")).to_contain_text("Alpha: 3.2590%")
        expect(test.get_by_role("status")).to_contain_text("Beta: 3.5306%")
        for label in ("Limiting quality:", "Alpha:", "Beta:"):
            assert test.get_by_role("status").get_by_text(label, exact=False).get_attribute("title")
        assert requests[-1]["sampling_unit_size"] == 2 and requests[-1]["aql"] == 0.015
        test.get_by_role("button", name="Cancel", exact=True).click()
        expect(plan.get_by_label("Sampling unit size", exact=False)).to_have_value("2")
        expect(plan.get_by_label("Alpha", exact=True)).to_have_value("5.00")
        expect(plan.get_by_label("Beta", exact=True)).to_have_value("10.00")

        plan.get_by_role("button", name="Test", exact=True).click()
        test.get_by_label("Lot size").fill("2000")
        test.get_by_label("Sample size").fill("80")
        test.get_by_label("Acceptance number").fill("3")
        test.get_by_label("Rejection number").fill("4")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("button", name="Save", exact=True)).to_be_enabled()
        page.keyboard.press("Escape")
        expect(plan.get_by_label("Sampling unit size", exact=False)).to_have_value("2")

        plan.get_by_role("button", name="Test", exact=True).click()
        test.get_by_label("Lot size").fill("2000")
        test.get_by_label("Sample size").fill("80")
        test.get_by_label("Acceptance number").fill("3")
        test.get_by_label("Rejection number").fill("4")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("button", name="Save", exact=True)).to_be_enabled()
        test.get_by_role("button", name="Save", exact=True).click()
        expect(plan.get_by_label("Sampling unit size", exact=False)).to_have_value("2")
        expect(plan.get_by_label("Alpha", exact=True)).to_have_value("3.2590")
        expect(plan.get_by_label("Beta", exact=True)).to_have_value("3.5306")

        plan.get_by_label("Name", exact=True).fill("Precision plan")
        plan.get_by_label("Characteristic", exact=True).fill("Threads")
        plan.get_by_role("button", name="Create", exact=True).click()
        expect(page.get_by_role("dialog", name="New Sampling Plan")).to_have_count(0)
        assert saved_requests[-1]["parameters"] == {
            "limiting_quality": 0.1, "beta": 0.03530625848113773,
            "aql": 0.015, "alpha": 0.03259037355683037,
        }
        page.get_by_role("button", name="Edit").click()
        plan = page.get_by_role("dialog", name="Edit Sampling Plan")
        expect(plan.get_by_label("Alpha", exact=True)).to_have_value("3.2590")
        expect(plan.get_by_label("Beta", exact=True)).to_have_value("3.5306")

        plan.get_by_role("button", name="Test", exact=True).click()
        expect(test.get_by_label("Sampling unit size")).to_have_count(0)
        test.get_by_role("button", name="Cancel", exact=True).click()
        expect(plan.get_by_label("Sampling unit size", exact=False)).to_have_value("2")
        plan.get_by_label("Sampling plan", exact=False).select_option("sampling-squeglia")
        plan.get_by_role("button", name="Test", exact=True).click()
        expect(test.get_by_label("AQL", exact=True)).to_have_count(0)
        expect(test.get_by_label("Sampling unit size")).to_have_count(0)
        expect(test.get_by_label("Sample size", exact=True)).to_be_visible()
        expect(test.get_by_label("Acceptance number")).to_have_count(0)
        expect(test.get_by_label("Rejection number")).to_have_count(0)
        expect(test.get_by_label("Beta", exact=True)).to_have_count(0)
        test.get_by_label("Lot size").fill("2")
        page.wait_for_timeout(500)
        assert not suggestions
        expect(test.get_by_label("Sample size", exact=True)).to_have_value("")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("alert")).to_have_text("No feasible sampling plan")
        expect(test.get_by_label("Sample size", exact=True)).to_have_value("")
        test.get_by_label("Lot size").fill("2222")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("alert")).to_have_text("Unable to verify plan")
        expect(test.get_by_label("Sample size", exact=True)).to_have_value("32")
        expect(test.get_by_role("button", name="Save", exact=True)).to_be_disabled()
        test.get_by_label("Lot size").fill("2000")
        assert len(suggestions) == 2
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_label("Sample size", exact=True)).to_have_value("32")
        expect(test.get_by_role("alert")).to_have_count(0)
        expect(test.get_by_role("status")).to_contain_text("Verified for 1000 sampling units")
        expect(test.get_by_role("status")).to_contain_text("Beta: 3.4337%")
        expect(test.get_by_role("button", name="Save", exact=True)).to_be_enabled()
        assert requests[-1] == {
            "plugin_id": "sampling-squeglia", "lot_quantity": 2000, "sampling_unit_size": 2,
            "limiting_quality": 0.1, "sample_size": 32, "acceptance_number": 0, "rejection_number": 1,
        }
        assert suggestions[-1] == {
            "lot_quantity": 2000, "sampling_unit_size": 2,
            "limiting_quality": 0.1, "beta": 0.03530625848113773,
        }
        test.get_by_label("Sample size", exact=True).fill("20")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("status")).to_contain_text("Acceptance number: 0; rejection number: 1.")
        expect(test.get_by_role("status")).to_contain_text("Beta: 12.1577%")
        assert requests[-1] == {
            "plugin_id": "sampling-squeglia", "lot_quantity": 2000, "sampling_unit_size": 2,
            "limiting_quality": 0.1, "sample_size": 20, "acceptance_number": 0, "rejection_number": 1,
        }
        test.get_by_label("Sample size", exact=True).fill("29")
        expect(test.get_by_role("status")).to_have_count(0)
        expect(test.get_by_role("button", name="Save", exact=True)).to_be_disabled()
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("status")).to_contain_text("Beta: 4.7101%")
        test.get_by_role("button", name="Cancel", exact=True).click()
        expect(plan.get_by_label("Beta", exact=True)).to_have_value("3.5306")
        plan.get_by_role("button", name="Test", exact=True).click()
        test.get_by_label("Lot size").fill("2000")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_label("Sample size", exact=True)).to_have_value("32")
        expect(test.get_by_role("status")).to_contain_text("Verified for 1000 sampling units")
        test.get_by_label("Sample size", exact=True).fill("29")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("status")).to_contain_text("Beta: 4.7101%")
        test.get_by_role("button", name="Save", exact=True).click()
        expect(plan.get_by_label("Beta", exact=True)).to_have_value("4.7101")
        plan.get_by_label("Beta", exact=True).fill("")
        plan.get_by_role("button", name="Test", exact=True).click()
        test.get_by_label("Lot size").fill("2000")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("alert")).to_contain_text("Enter limiting quality and beta")
        test.get_by_label("Sample size", exact=True).fill("20")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("status")).to_contain_text("Beta: 12.1577%")
        test.get_by_role("button", name="Cancel", exact=True).click()
        plan.get_by_label("Beta", exact=True).fill("3.530625848113773")
        plan.get_by_role("button", name="Test", exact=True).click()
        test.get_by_label("Lot size").fill("2000")
        test.get_by_role("button", name="Execute").click()
        expect(test.get_by_role("status")).to_contain_text("Beta: 3.4337%")
        test.get_by_role("button", name="Save", exact=True).click()
        expect(plan.get_by_label("Beta", exact=True)).to_have_value("3.4337")
        plan.get_by_label("Sampling plan", exact=False).select_option("sampling-z19")
        expect(plan.get_by_role("button", name="Test", exact=True)).to_be_disabled()
        plan.get_by_label("Sampling plan", exact=False).select_option("sampling-z14")
        plan.get_by_label("Limiting quality", exact=True).fill("8.2")
        plan.get_by_label("Beta", exact=True).fill("0.000000001")
        plan.get_by_label("Alpha", exact=True).focus()
        expect(plan.get_by_label("Limiting quality", exact=True)).to_have_value("8.20")
        expect(plan.get_by_label("Beta", exact=True)).to_have_value("0.0000")
        expect(plan.get_by_text("Rounded for display; actual value:", exact=False)).to_be_visible()
        plan.get_by_role("button", name="Save", exact=True).click()
        expect(plan).to_have_count(0)
        assert saved_requests[-1]["parameters"]["limiting_quality"] == 0.082
        assert saved_requests[-1]["parameters"]["beta"] == 1e-11
        assert saved_requests[-1]["parameters"]["alpha"] == 0.03259037355683037
        browser.close()
