"""Smoke-test built static clients."""

import json
import os
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from playwright.sync_api import expect, sync_playwright


class ClientHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, auth_mode, **kwargs):
        self.auth_mode = auth_mode
        super().__init__(*args, **kwargs)

    def do_GET(self):
        if self.path == "/health" or self.path.startswith("/api/"):
            if self.path == "/health":
                response = {"auth_mode": self.auth_mode}
            else:
                data = {"erp_type": "MOCK"} if self.path.startswith("/api/v1/erp/simulator/options") else []
                response = {"data": data, "meta": {"pagination": {"has_more": False}}}
            body = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            super().do_GET()


@contextmanager
def serve_client(client, auth_mode):
    root = Path(os.environ.get("MES_CLIENT_ASSETS_DIR", Path(__file__).resolve().parents[1] / "dist"))
    assets = root / client
    if not (assets / "index.html").is_file():
        pytest.skip(f"Build client assets first: {assets}")

    handler = partial(ClientHandler, directory=str(assets), auth_mode=auth_mode)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize("client", ["run_time", "erp_simulator", "wip_client", "inv_client"])
def test_production_client_renders_authentication(client):
    with serve_client(client, "local") as url, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url)
            expect(page.get_by_text("Sign in to continue")).to_be_visible()
            expect(page.get_by_label("Username")).to_be_visible()
            assert errors == []
        finally:
            browser.close()


@pytest.mark.parametrize(
    ("client", "title"),
    [
        ("run_time", "MES Runtime — Shop Floor"),
        ("erp_simulator", "ERP Simulator"),
        ("inv_client", "MES AI - Inventory"),
    ],
)
def test_production_client_renders_without_authentication(client, title):
    with serve_client(client, "none") as url, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url)
            expect(page.get_by_text(title, exact=True).first).to_be_visible()
            assert errors == []
        finally:
            browser.close()


def test_production_wip_tracking_default_and_override():
    default = os.environ.get("MES_TEST_WIP_DEFAULT", "unit")
    default_label = "Lot Number" if default == "lot" else "Serial Number"
    with serve_client("wip_client", "none") as url, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(url)
            expect(page.get_by_label(default_label)).to_be_visible()
            page.goto(f"{url}?tracking=lot")
            expect(page.get_by_label("Lot Number")).to_be_visible()
            page.goto(f"{url}?tracking=unit")
            expect(page.get_by_label("Serial Number")).to_be_visible()
        finally:
            browser.close()
