"""Browser-level archive transfer tests using isolated API fixtures."""

import json
import os
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import Page, Route, expect, sync_playwright


SUPPLIER = {
    "id": "supplier-old", "name": "Acme", "description": "ERP vendor",
    "source_system": "oracle", "external_id": "ERP-42", "is_active": True,
}
MATERIAL = {
    "id": "material-old", "code": "MAT", "name": "Material", "description": None,
    "material_type": "raw", "uom_id": "uom-old", "uom_symbol": "kg",
    "shelf_life_days": None, "sampling_unit_size": 5, "tracking": "lot",
    "supplier_ids": ["supplier-old"], "preferred_supplier_id": "supplier-old",
}
PLAN = {
    "id": "plan-old", "name": "Incoming", "description": None, "characteristic": "Length",
    "severity": "Major", "plugin_id": "sampling-z14",
    "parameters": {"limiting_quality": 0.1, "beta": 0.1, "aql": 0.01, "alpha": 0.05},
    "material_ids": ["material-old"], "sampling_unit_size": 5,
    "limit_direction": None, "specification_limit": None,
}
ROLE = {
    "id": "role-old", "name": "quality", "description": "Inspectors",
    "is_system": False, "permissions": ["material.read", "quality.inspect"],
}
USER = {
    "id": "user-old", "username": "inspector", "email": "inspector@example.invalid",
    "full_name": "Inspector", "is_active": True, "idp_issuer": None,
    "roles": ["quality"], "hashed_password": "must-not-be-exported",
}


class FixtureApi:
    def __init__(self, source: bool) -> None:
        self.source = source
        self.suppliers = [SUPPLIER.copy()] if source else []
        self.materials = [MATERIAL.copy()] if source else []
        self.plans = [PLAN.copy()] if source else []
        self.roles = [ROLE.copy()] if source else []
        self.users = [USER.copy()] if source else []
        self.paginated_materials = False
        self.writes: list[tuple[str, str, dict]] = []

    def route(self, route: Route) -> None:
        request = route.request
        path = urlparse(request.url).path.removeprefix("/api/v1")
        if request.method == "GET":
            if path == "/materials" and self.paginated_materials:
                second_page = "cursor" in parse_qs(urlparse(request.url).query)
                route.fulfill(json={
                    "data": self.materials if second_page else [],
                    "meta": {"pagination": {"has_more": not second_page, "cursor": None if second_page else "next"}},
                })
                return
            data = {
                "/suppliers/material-directory": {"suppliers": self.suppliers, "materials": []},
                "/materials": self.materials,
                "/sampling-plans": self.plans,
                "/auth/users": self.users,
                "/auth/roles": self.roles,
                "/uom": [{"id": "uom-target", "symbol": "kg"}],
            }.get(path, [])
            if path == "/materials/material-old" and self.source:
                data = MATERIAL
            route.fulfill(json={"data": data, "meta": {"pagination": {"has_more": False, "cursor": None}}})
            return

        body = request.post_data_json or {}
        self.writes.append((request.method, path, body))
        if path == "/suppliers/import":
            data = {**body, "id": "supplier-new", "is_active": True}
            self.suppliers.append(data)
        elif path == "/materials":
            data = {**body, "id": "material-new", "uom_symbol": "kg", "is_active": True}
            self.materials.append(data)
        elif path == "/sampling-plans":
            data = {**body, "id": "plan-new"}
            self.plans.append(data)
        elif path == "/auth/roles":
            data = {**body, "id": "role-new", "permissions": [], "is_system": False}
            self.roles.append(data)
        elif path == "/auth/users":
            data = {**body, "id": "user-new", "roles": [], "is_active": True}
            self.users.append(data)
        elif request.method == "PUT" and path.startswith("/auth/users/"):
            existing = next(user for user in self.users if path.endswith(user["id"]))
            data = {**existing, **body}
        else:
            data = {}
        route.fulfill(status=201, json={"data": data})


def configure(page: Page, fixture: FixtureApi) -> None:
    page.add_init_script("window.showSaveFilePicker = undefined")
    page.route("**/health", lambda route: route.fulfill(json={"auth_mode": "none"}))
    page.route("**/api/v1/**", fixture.route)


def test_round_trip_new_categories_and_relationships(tmp_path: Path) -> None:
    url = os.environ.get("DT_CLIENT_URL", "http://127.0.0.1:5173")
    archive_path = tmp_path / "transfer.zip"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        source = browser.new_page()
        configure(source, FixtureApi(source=True))
        source.goto(f"{url}/sites")
        source.locator("nav").get_by_role("button", name="Export", exact=True).click()
        dialog = source.get_by_role("dialog", name="Export Design Time Objects")
        for category in ("Suppliers", "Materials", "Sampling Plans", "Users", "Roles"):
            dialog.get_by_label(f"Select all {category}").check()
        with source.expect_download() as downloaded:
            dialog.get_by_role("button", name="Export", exact=True).click()
        downloaded.value.save_as(archive_path)
        with zipfile.ZipFile(archive_path) as archive:
            records = {name.split("/")[0]: json.loads(archive.read(name))
                       for name in archive.namelist() if name.endswith(".json")}
        assert set(records) == {"suppliers", "materials", "sampling_plans", "users", "roles"}
        assert records["suppliers"]["external_id"] == "ERP-42"
        assert records["materials"]["supplier_refs"][0]["external_id"] == "ERP-42"
        assert records["sampling_plans"]["material_refs"] == [{"id": "material-old", "code": "MAT"}]
        assert "hashed_password" not in records["users"] and "password" not in records["users"]
        assert records["users"]["roles"] == ["quality"]
        assert records["roles"]["permissions"] == ROLE["permissions"]

        target_fixture = FixtureApi(source=False)
        target = browser.new_page()
        configure(target, target_fixture)
        target.goto(f"{url}/sites")
        target.locator("nav").get_by_role("button", name="Import", exact=True).click()
        dialog = target.get_by_role("dialog", name="Import")
        dialog.locator('input[type="file"]').set_input_files(archive_path)
        expect(dialog.get_by_text("No conflicts detected", exact=False)).to_be_visible()
        expect(dialog.get_by_text("Passwords are not exported.", exact=False)).to_be_visible()
        dialog.get_by_role("button", name="Import", exact=True).click()
        expect(dialog.get_by_text("Import complete")).to_be_visible(timeout=20000)
        expect(dialog.get_by_text("Error details:")).to_have_count(0)
        writes = {(method, path): body for method, path, body in target_fixture.writes}
        assert writes[("POST", "/suppliers/import")]["external_id"] == "ERP-42"
        material = writes[("POST", "/materials")]
        assert material["supplier_ids"] == ["supplier-new"]
        assert material["preferred_supplier_id"] == "supplier-new"
        assert material["sampling_unit_size"] == 5
        assert writes[("POST", "/sampling-plans")]["material_ids"] == ["material-new"]
        assert writes[("POST", "/auth/roles/role-new/permissions")]["add"] == ROLE["permissions"]
        assert ("POST", "/auth/users/user-new/roles/role-new") in writes
        password = writes[("POST", "/auth/users")]["password"]
        assert len(password) == 64 and password != "must-not-be-exported"
        browser.close()


def write_archive(path: Path, records: dict[str, dict]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for folder, record in records.items():
            archive.writestr(f"{folder}/item.json", json.dumps(record))


def test_overwrite_updates_roles_users_and_related_objects(tmp_path: Path) -> None:
    archive_path = tmp_path / "conflicts.zip"
    write_archive(archive_path, {
        "suppliers": SUPPLIER,
        "sampling_plans": {**PLAN, "material_refs": [{"id": "material-old", "code": "MAT"}]},
        "roles": ROLE,
        "users": USER,
    })
    fixture = FixtureApi(source=True)
    fixture.suppliers = [{**SUPPLIER, "id": "supplier-target"}]
    fixture.materials = [{**MATERIAL, "id": "material-target"}]
    fixture.plans = [{**PLAN, "id": "plan-target"}]
    fixture.roles = [
        {**ROLE, "id": "role-target", "permissions": ["old.permission"]},
        {**ROLE, "id": "legacy-role", "name": "legacy", "permissions": []},
    ]
    fixture.users = [{**USER, "id": "user-target", "roles": ["legacy"]}]
    url = os.environ.get("DT_CLIENT_URL", "http://127.0.0.1:5173")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        configure(page, fixture)
        page.goto(f"{url}/sites")
        page.locator("nav").get_by_role("button", name="Import", exact=True).click()
        dialog = page.get_by_role("dialog", name="Import")
        dialog.locator('input[type="file"]').set_input_files(archive_path)
        expect(dialog.get_by_text("4 objects already", exact=False)).to_be_visible()
        dialog.get_by_role("button", name="Overwrite All").click()
        expect(dialog.get_by_text("Import complete")).to_be_visible(timeout=20000)
        expect(dialog.get_by_text("Error details:")).to_have_count(0)
        writes = {(method, path): body for method, path, body in fixture.writes}
        assert writes[("PATCH", "/suppliers/supplier-target")]["name"] == "Acme"
        assert writes[("PUT", "/auth/roles/role-target")]["description"] == "Inspectors"
        assert writes[("POST", "/auth/roles/role-target/permissions")] == {
            "add": ROLE["permissions"], "remove": ["old.permission"],
        }
        assert "password" not in writes[("PUT", "/auth/users/user-target")]
        assert ("POST", "/auth/users/user-target/roles/role-target") in writes
        assert ("DELETE", "/auth/users/user-target/roles/legacy-role") in writes
        assert writes[("PUT", "/sampling-plans/plan-target")]["material_ids"] == ["material-target"]
        browser.close()


def test_system_role_conflict_does_not_change_role_or_user(tmp_path: Path) -> None:
    archive_path = tmp_path / "system.zip"
    write_archive(archive_path, {"roles": {**ROLE, "is_system": True}, "users": USER})
    fixture = FixtureApi(source=True)
    fixture.roles = [{**ROLE, "id": "role-target", "is_system": True}]
    fixture.users = [{**USER, "id": "user-target"}]
    url = os.environ.get("DT_CLIENT_URL", "http://127.0.0.1:5173")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        configure(page, fixture)
        page.goto(f"{url}/sites")
        page.locator("nav").get_by_role("button", name="Import", exact=True).click()
        dialog = page.get_by_role("dialog", name="Import")
        dialog.locator('input[type="file"]').set_input_files(archive_path)
        dialog.get_by_role("button", name="Overwrite All").click()
        expect(dialog.get_by_text("Import complete")).to_be_visible(timeout=20000)
        expect(dialog.get_by_text("Built-in system roles cannot be overwritten", exact=False)).to_be_visible()
        expect(dialog.get_by_text('Role "quality" failed to import', exact=False)).to_be_visible()
        assert not [entry for entry in fixture.writes if entry[1].startswith("/auth/")]
        browser.close()


def test_export_other_categories_when_auth_lists_are_forbidden() -> None:
    fixture = FixtureApi(source=True)
    url = os.environ.get("DT_CLIENT_URL", "http://127.0.0.1:5173")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        configure(page, fixture)
        page.route("**/api/v1/auth/**", lambda route: route.fulfill(
            status=403, json={"error": {"message": "Forbidden"}},
        ))
        page.goto(f"{url}/sites")
        page.locator("nav").get_by_role("button", name="Export", exact=True).click()
        dialog = page.get_by_role("dialog", name="Export Design Time Objects")
        expect(dialog.get_by_role("alert")).to_contain_text("Users and Roles")
        dialog.get_by_label("Select all Suppliers").check()
        expect(dialog.get_by_role("button", name="Export", exact=True)).to_be_enabled()
        browser.close()


def test_missing_references_and_oidc_users_are_reported_without_writes(tmp_path: Path) -> None:
    archive_path = tmp_path / "missing.zip"
    write_archive(archive_path, {
        "sampling_plans": {**PLAN, "material_refs": [{"id": "material-old", "code": "MAT"}]},
        "users": {**USER, "idp_issuer": "https://identity.example.invalid"},
    })
    fixture = FixtureApi(source=False)
    url = os.environ.get("DT_CLIENT_URL", "http://127.0.0.1:5173")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        configure(page, fixture)
        page.goto(f"{url}/sites")
        page.locator("nav").get_by_role("button", name="Import", exact=True).click()
        dialog = page.get_by_role("dialog", name="Import")
        dialog.locator('input[type="file"]').set_input_files(archive_path)
        dialog.get_by_role("button", name="Import", exact=True).click()
        expect(dialog.get_by_text("Import complete")).to_be_visible(timeout=20000)
        expect(dialog.get_by_text("OIDC users must be provisioned", exact=False)).to_be_visible()
        expect(dialog.get_by_text('Material "MAT" is missing', exact=False)).to_be_visible()
        assert not fixture.writes
        browser.close()


def test_ambiguous_plan_and_malformed_archive_are_rejected(tmp_path: Path) -> None:
    ambiguous = tmp_path / "ambiguous.zip"
    malformed = tmp_path / "malformed.zip"
    write_archive(ambiguous, {
        "sampling_plans": {**PLAN, "material_refs": [{"id": "material-old", "code": "MAT"}]},
    })
    write_archive(malformed, {"users": {"id": "incomplete"}})
    fixture = FixtureApi(source=True)
    fixture.plans.append({**PLAN, "id": "second-plan"})
    url = os.environ.get("DT_CLIENT_URL", "http://127.0.0.1:5173")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        configure(page, fixture)
        page.goto(f"{url}/sites")
        for archive, message in (
            (ambiguous, "ambiguous duplicate names"),
            (malformed, "Invalid users record"),
        ):
            page.locator("nav").get_by_role("button", name="Import", exact=True).click()
            dialog = page.get_by_role("dialog", name="Import")
            dialog.locator('input[type="file"]').set_input_files(archive)
            expect(dialog.get_by_text(message, exact=False)).to_be_visible()
            dialog.get_by_role("button", name="Close", exact=True).click()
        assert not fixture.writes
        browser.close()


def test_skip_conflicting_material_does_not_require_its_supplier(tmp_path: Path) -> None:
    archive_path = tmp_path / "skip.zip"
    write_archive(archive_path, {
        "materials": {
            **MATERIAL,
            "supplier_refs": [{key: SUPPLIER[key] for key in ("id", "name", "source_system", "external_id")}],
        },
    })
    fixture = FixtureApi(source=True)
    fixture.suppliers = []
    fixture.paginated_materials = True
    url = os.environ.get("DT_CLIENT_URL", "http://127.0.0.1:5173")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        configure(page, fixture)
        page.goto(f"{url}/sites")
        page.locator("nav").get_by_role("button", name="Import", exact=True).click()
        dialog = page.get_by_role("dialog", name="Import")
        dialog.locator('input[type="file"]').set_input_files(archive_path)
        dialog.get_by_role("button", name="Skip All").click()
        expect(dialog.get_by_text("Import complete")).to_be_visible(timeout=20000)
        expect(dialog.get_by_text("Error details:")).to_have_count(0)
        assert not fixture.writes
        browser.close()
