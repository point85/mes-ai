import http.server
import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows installer checks")
CHECK_SCRIPT = Path(__file__).resolve().parents[2] / "installer" / "check-server.ps1"


def run_check(check: str, port: int, shell: str = "powershell.exe") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(CHECK_SCRIPT),
            "-Check",
            check,
            "-Port",
            str(port),
            "-TimeoutSeconds",
            "1",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_port_and_health_checks(shell):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not available")
    class HealthHandler(http.server.BaseHTTPRequestHandler):
        status = "ok"

        def do_GET(self):
            body = json.dumps({"status": self.status}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), HealthHandler)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert run_check("PortFree", port, shell).returncode != 0
        assert run_check("Healthy", port, shell).returncode == 0
        HealthHandler.status = "error"
        assert run_check("Healthy", port, shell).returncode != 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join()

    assert run_check("PortFree", port, shell).returncode == 0
    assert run_check("Healthy", port, shell).returncode != 0


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("secure", 0),
        ("other-user", 1),
        ("service-write", 1),
        ("untrusted-owner", 1),
        ("missing-service", 1),
        ("reparse", 1),
    ],
)
@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_config_security_checks(tmp_path, scenario, expected, shell):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not available")
    wrapper = tmp_path / "mock-acl.ps1"
    wrapper.write_text(
        r"""
param([string]$Scenario, [string]$Script)
function Get-Item {
    param([string]$LiteralPath, [switch]$Force)
    $attributes = [System.IO.FileAttributes]::Directory
    if ($Scenario -eq 'reparse') { $attributes = $attributes -bor [System.IO.FileAttributes]::ReparsePoint }
    return [pscustomobject]@{ Attributes = $attributes }
}
function Get-Acl {
    param([string]$LiteralPath)
    $ownerSid = if ($Scenario -eq 'untrusted-owner') { 'S-1-5-32-545' } else { 'S-1-5-18' }
    $owner = ([System.Security.Principal.SecurityIdentifier]::new($ownerSid)).Translate(
        [System.Security.Principal.NTAccount]).Value
    $rules = @()
    if ($Scenario -ne 'missing-service') {
        $rights = if ($Scenario -eq 'service-write') {
            [System.Security.AccessControl.FileSystemRights]::Modify
        } else {
            [System.Security.AccessControl.FileSystemRights]::ReadAndExecute
        }
        $rules += [pscustomobject]@{
            IdentityReference = [System.Security.Principal.SecurityIdentifier]::new('S-1-5-19')
            FileSystemRights = $rights
            AccessControlType = [System.Security.AccessControl.AccessControlType]::Allow
        }
    }
    if ($Scenario -eq 'other-user') {
        $rules += [pscustomobject]@{
            IdentityReference = [System.Security.Principal.SecurityIdentifier]::new('S-1-5-32-545')
            FileSystemRights = [System.Security.AccessControl.FileSystemRights]::Read
            AccessControlType = [System.Security.AccessControl.AccessControlType]::Allow
        }
    }
    return [pscustomobject]@{ Owner = $owner; Access = $rules }
}
. $Script -Check ConfigSecure -ConfigDir 'C:\MES-test'
""",
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(wrapper),
            "-Scenario",
            scenario,
            "-Script",
            str(CHECK_SCRIPT),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == expected, result.stderr
