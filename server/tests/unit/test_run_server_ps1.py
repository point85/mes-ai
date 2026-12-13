import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows development launcher")
ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize("inherited_mode", [None, "local", "oidc"])
@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_development_launcher_disables_auth_without_changing_caller(tmp_path, inherited_mode, shell):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not available")
    launcher = tmp_path / "run-server.ps1"
    shutil.copyfile(ROOT / "run-server.ps1", launcher)
    activation = tmp_path / ".venv" / "Scripts" / "Activate.ps1"
    activation.parent.mkdir(parents=True)
    activation.write_text("", encoding="utf-8")
    server = tmp_path / "server"
    server.mkdir()
    (server / ".env").write_text("MES_AUTH_MODE=local\n", encoding="utf-8")

    def quote(path):
        return str(path).replace("'", "''")

    command = (
        "$ErrorActionPreference = 'Stop'; "
        "Import-Module \"$PSHOME\\Modules\\Microsoft.PowerShell.Management\\Microsoft.PowerShell.Management.psd1\"; "
        "Import-Module \"$PSHOME\\Modules\\Microsoft.PowerShell.Utility\\Microsoft.PowerShell.Utility.psd1\"; "
        "Import-Module \"$PSHOME\\Modules\\Microsoft.PowerShell.Security\\Microsoft.PowerShell.Security.psd1\"; "
        "function global:psql { '1' }; "
        "function global:alembic { $global:LASTEXITCODE = 0 }; "
        "function global:uvicorn { "
        f"$mode = & '{quote(sys.executable)}' -c "
        "'from mes.config import settings; print(settings.AUTH_MODE)'; "
        "if ($LASTEXITCODE -ne 0) { throw 'Settings inspection failed' }; "
        "Write-Output ('SERVER_AUTH=' + $mode) }; "
        f"& '{quote(launcher)}' PostgreSQL test_db; "
        "Write-Output ('AFTER_AUTH=' + "
        "[Environment]::GetEnvironmentVariable('MES_AUTH_MODE', 'Process'))"
    )
    env = os.environ.copy()
    if inherited_mode is None:
        env.pop("MES_AUTH_MODE", None)
    else:
        env["MES_AUTH_MODE"] = inherited_mode
    result = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "SERVER_AUTH=none" in result.stdout
    assert f"AFTER_AUTH={inherited_mode or ''}" in result.stdout.splitlines()
