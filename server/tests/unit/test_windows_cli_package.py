import os
import json
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows CLI packaging")
INSTALLER = Path(__file__).resolve().parents[2] / "installer"
ROOT = INSTALLER.parents[1]


def powershell(script, *arguments, shell="powershell.exe"):
    return subprocess.run(
        [
            shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(script), *map(str, arguments),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize("arguments", [(), ("-Help",), ("-h",)])
def test_installer_help_needs_no_package_or_privileges(arguments):
    result = powershell(INSTALLER / "manage-server.ps1", *arguments)
    assert result.returncode == 0, result.stdout + result.stderr
    for text in ("Usage:", "Validate", "Install", "Upgrade", "Uninstall", "-EnvFile", "-Help"):
        assert text in result.stdout
    assert "Checking " not in result.stdout


def test_installer_requires_action_when_other_arguments_given():
    result = powershell(INSTALLER / "manage-server.ps1", "-EnvFile", "example.env")
    assert result.returncode != 0
    assert "An action is required" in result.stderr


def test_powershell_7_install_reaches_administrator_check():
    if not shutil.which("pwsh.exe"):
        pytest.skip("PowerShell 7 is not available")
    elevated = subprocess.run(
        [
            "pwsh.exe", "-NoProfile", "-NonInteractive", "-Command",
            "([Security.Principal.WindowsPrincipal]::new("
            "[Security.Principal.WindowsIdentity]::GetCurrent())).IsInRole("
            "[Security.Principal.WindowsBuiltInRole]::Administrator)",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    if elevated.stdout.strip() != "False":
        pytest.skip("Do not exercise install from an elevated process")
    result = powershell(
        INSTALLER / "manage-server.ps1", "Install", "-EnvFile", "example.env", shell="pwsh.exe"
    )
    assert result.returncode != 0
    assert "elevated administrator" in result.stderr
    assert "Run this command with Windows PowerShell" not in result.stderr


def run_install_preflight(tmp_path, *, service=False, registration=None, env_file=True, shell):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not available")
    def quote(path):
        return str(path).replace("'", "''")

    script = quote(INSTALLER / "manage-server.ps1")
    app = quote(tmp_path / "application")
    data = quote(tmp_path / "configuration")
    registry = quote(tmp_path / "registration")
    selected = quote(tmp_path / "selected.env") if env_file else ""
    registration_value = {
        None: "@{}",
        "invalid": "@{ App = $app; Data = $data; Status = 'Installed' }",
        "incomplete": "@{ App = $app }",
        "retained": "@{ App = $app; Data = $data; Status = 'Retained' }",
    }[registration]
    command = (
        f". '{script}' -Action Validate; "
        f"$script:app = '{app}'; $script:data = '{data}'; "
        f"$script:registry = '{registry}'; "
        f"function Get-ServiceInfo {{ if (${str(service).lower()}) "
        "{ return [pscustomobject]@{ Name = 'MesAI' } } }; "
        f"function Get-ItemProperty {{ param($LiteralPath) return [pscustomobject]{registration_value} }}; "
        f"try {{ $reuse = Get-InstallReuse '{selected}'; "
        'Write-Output "Reuse=$reuse" } '
        "catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }"
    )
    return subprocess.run(
        [
            shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-Command", command,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_install_reports_all_existing_conflicts(tmp_path, shell):
    (tmp_path / "application").mkdir()
    (tmp_path / "configuration").mkdir()
    (tmp_path / "configuration" / ".env").write_text("unchanged", encoding="utf-8")
    (tmp_path / "registration").touch()
    (tmp_path / "selected.env").touch()
    result = run_install_preflight(tmp_path, service=True, registration="invalid", shell=shell)
    assert result.returncode != 0
    for text in (
        "Service: MesAI",
        f"CLI registration: {tmp_path / 'registration'}",
        f"Installation directory: {tmp_path / 'application'}",
        f"Configuration directory: {tmp_path / 'configuration'}",
        f"Existing configuration file: {tmp_path / 'configuration' / '.env'}",
        "Nothing was changed.",
    ):
        assert text in result.stderr
    assert (tmp_path / "configuration" / ".env").read_text(encoding="utf-8") == "unchanged"


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_install_reports_files_and_incomplete_registration(tmp_path, shell):
    (tmp_path / "application").touch()
    (tmp_path / "configuration").touch()
    (tmp_path / "registration").touch()
    result = run_install_preflight(tmp_path, registration="incomplete", shell=shell)
    assert result.returncode != 0
    assert f"Installation file: {tmp_path / 'application'}" in result.stderr
    assert f"Configuration file: {tmp_path / 'configuration'}" in result.stderr
    assert f"CLI registration: {tmp_path / 'registration'}" in result.stderr


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_install_allows_retained_configuration_without_env_file(tmp_path, shell):
    (tmp_path / "configuration").mkdir()
    (tmp_path / "configuration" / ".env").touch()
    (tmp_path / "registration").touch()
    result = run_install_preflight(tmp_path, registration="retained", env_file=False, shell=shell)
    assert result.returncode == 0, result.stderr
    assert "Reuse=True" in result.stdout


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_install_allows_replacement_configuration_on_reinstall(tmp_path, shell):
    (tmp_path / "configuration").mkdir()
    (tmp_path / "registration").touch()
    (tmp_path / "selected.env").touch()
    result = run_install_preflight(tmp_path, registration="retained", shell=shell)
    assert result.returncode == 0, result.stderr
    assert "Reuse=True" in result.stdout


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_install_rejects_missing_replacement_configuration(tmp_path, shell):
    (tmp_path / "configuration").mkdir()
    (tmp_path / "configuration" / ".env").write_text("old", encoding="utf-8")
    (tmp_path / "registration").touch()
    result = run_install_preflight(tmp_path, registration="retained", shell=shell)
    assert result.returncode != 0
    assert "existing configuration file" in result.stderr
    assert (tmp_path / "configuration" / ".env").read_text(encoding="utf-8") == "old"


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_reinstall_still_reports_service_conflict(tmp_path, shell):
    (tmp_path / "configuration").mkdir()
    (tmp_path / "registration").touch()
    (tmp_path / "selected.env").touch()
    result = run_install_preflight(tmp_path, service=True, registration="retained", shell=shell)
    assert result.returncode != 0
    assert "Service: MesAI" in result.stderr
    assert "CLI registration:" not in result.stderr
    assert "Configuration directory:" not in result.stderr


def run_retained_configuration(tmp_path, shell, source, *, fail_check=0, fail_stage=False):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not available")
    def quote(path):
        return str(path).replace("'", "''")

    script = quote(INSTALLER / "manage-server.ps1")
    data = quote(tmp_path / "configuration")
    selected = quote(source) if source else ""
    command = (
        f". '{script}' -Action Validate; $script:data = '{data}'; $script:checks = 0; "
        "function Invoke-Check { param($Check) $script:checks++; "
        f"if ($script:checks -eq {fail_check}) {{ throw 'Security check failed' }} }}; "
        "function New-ConfigurationStage { param($Path, $Existing) "
        + ("throw 'Stage creation failed'" if fail_stage else
           "return [IO.File]::Open($Path, [IO.FileMode]::CreateNew, "
           "[IO.FileAccess]::Write, [IO.FileShare]::None)")
        + " }; "
        f"try {{ Set-RetainedConfiguration '{selected}'; "
        'Write-Output "Checks=$script:checks" } '
        "catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }"
    )
    return subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command],
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_reinstall_replaces_configuration_and_keeps_backup(tmp_path, shell):
    data = tmp_path / "configuration"
    data.mkdir()
    (data / ".env").write_bytes(b"old settings")
    source = tmp_path / "selected.env"
    source.write_bytes(b"new settings")
    result = run_retained_configuration(tmp_path, shell, source)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Checks=2" in result.stdout
    assert (data / ".env").read_bytes() == b"new settings"
    backups = list(data.glob(".env.backup-*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == b"old settings"
    assert str(backups[0]) in result.stdout
    assert not list(data.glob(".env.stage-*"))


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
@pytest.mark.parametrize("same_file", [False, True])
def test_reinstall_reuses_retained_configuration(tmp_path, shell, same_file):
    data = tmp_path / "configuration"
    data.mkdir()
    target = data / ".env"
    target.write_bytes(b"old settings")
    result = run_retained_configuration(tmp_path, shell, target if same_file else None)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Checks=1" in result.stdout
    assert target.read_bytes() == b"old settings"
    assert not list(data.glob(".env.*"))


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
@pytest.mark.parametrize("fail_check,fail_stage", [(1, False), (0, True), (2, False)])
def test_reinstall_preserves_configuration_on_failure(tmp_path, shell, fail_check, fail_stage):
    data = tmp_path / "configuration"
    data.mkdir()
    target = data / ".env"
    target.write_bytes(b"old settings")
    source = tmp_path / "selected.env"
    source.write_bytes(b"new settings")
    result = run_retained_configuration(
        tmp_path, shell, source, fail_check=fail_check, fail_stage=fail_stage
    )
    assert result.returncode != 0
    assert target.read_bytes() == b"old settings"
    assert not list(data.glob(".env.stage-*"))
    if fail_check == 2:
        assert "previous configuration was restored" in result.stderr
        rejected = list(data.glob(".env.rejected-*"))
        assert len(rejected) == 1
        assert rejected[0].read_bytes() == b"new settings"


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_install_accepts_new_configuration_without_conflicts(tmp_path, shell):
    (tmp_path / "selected.env").touch()
    result = run_install_preflight(tmp_path, shell=shell)
    assert result.returncode == 0, result.stderr
    assert "Reuse=False" in result.stdout


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_new_service_is_manual_and_has_description(shell):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not available")
    script = str(INSTALLER / "manage-server.ps1").replace("'", "''")
    command = (
        f". '{script}' -Action Validate; "
        "$script:settings = @{}; $script:events = [Collections.Generic.List[string]]::new(); "
        "function Invoke-Checked { param($Executable, [string[]]$Arguments, $Operation); "
        "$script:events.Add($Arguments[0]); "
        "if ($Arguments[0] -eq 'set') { $script:settings[$Arguments[2]] = $Arguments[3] } }; "
        "function New-Item { param($Path, [switch]$Force) }; "
        "function New-ItemProperty { param($LiteralPath, $Name, $Value, $PropertyType, [switch]$Force) }; "
        "function Start-HealthyService { $script:events.Add('health') }; "
        "Register-ManagedService 'nssm.exe' ([version]'1.2.3'); "
        "[pscustomobject]@{ Start = $script:settings['Start']; "
        "Description = $script:settings['Description']; Events = $script:events; "
        "ServiceCreated = $script:serviceCreated } | ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        [
            shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-Command", command,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    configured = json.loads(result.stdout)
    assert configured["Start"] == "SERVICE_DEMAND_START"
    assert configured["Description"] == "MES AI server for Vite runtime clients."
    assert configured["Events"][0] == "install"
    assert configured["Events"][-1] == "health"
    assert configured["ServiceCreated"] is True


def test_new_service_description_failure_keeps_cleanup_enabled():
    script = str(INSTALLER / "manage-server.ps1").replace("'", "''")
    command = (
        f". '{script}' -Action Validate; "
        "function Invoke-Checked { param($Executable, [string[]]$Arguments, $Operation); "
        "if ($Arguments[0] -eq 'set' -and $Arguments[2] -eq 'Description') "
        "{ throw 'Description could not be set' } }; "
        "function Start-HealthyService { throw 'Health check should not run' }; "
        "try { Register-ManagedService 'nssm.exe' ([version]'1.2.3'); exit 1 } "
        "catch { if ($_.Exception.Message -ne 'Description could not be set' -or "
        "-not $script:serviceCreated) { exit 1 }; exit 0 }"
    )
    result = subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-Command", command,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture
def extracted_package(tmp_path):
    nssm = os.environ.get("MES_NSSM_PATH") or shutil.which("nssm.exe")
    if not nssm:
        pytest.skip("Set MES_NSSM_PATH to the supported NSSM executable")
    bundle = tmp_path / "source"
    for path in (
        "mes-server.exe",
        "_internal/alembic.ini",
        "_internal/alembic/env.pyc",
        "_internal/alembic/versions/revision.pyc",
        "_internal/plugins/system/plugin/manifest.yaml",
    ):
        target = bundle / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"test")
    archive = tmp_path / "package.zip"
    result = powershell(
        INSTALLER / "build-cli-package.ps1",
        "-BundleDir", bundle, "-NssmPath", nssm, "-Version", "1.2.3", "-OutputPath", archive,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    package = tmp_path / "extracted"
    with zipfile.ZipFile(archive) as source:
        source.extractall(package)
    return package


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_validate_package_and_reject_modified_bundle(extracted_package, shell):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not available")
    script = extracted_package / "manage-server.ps1"
    result = powershell(script, "Validate", shell=shell)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Package validation passed" in result.stdout

    (extracted_package / "bundle" / "mes-server.exe").write_bytes(b"changed")
    result = powershell(script, "Validate", shell=shell)
    assert result.returncode != 0
    assert "hash mismatch" in result.stderr


def test_reject_unlisted_package_file(extracted_package):
    (extracted_package / "unexpected.txt").write_text("unexpected")
    result = powershell(extracted_package / "manage-server.ps1", "Validate")
    assert result.returncode != 0
    assert "Unexpected package file" in result.stderr


def test_reject_manifest_path_traversal(extracted_package):
    with (extracted_package / "manifest.txt").open("a", encoding="utf-8") as manifest:
        manifest.write(f"{'A' * 64} ..\\outside.txt\n")
    result = powershell(extracted_package / "manage-server.ps1", "Validate")
    assert result.returncode != 0
    assert "Invalid package path" in result.stderr


def test_copied_bundle_must_match_manifest(extracted_package, tmp_path):
    copied = tmp_path / "installed"
    shutil.copytree(extracted_package / "bundle", copied)
    shutil.copyfile(extracted_package / "nssm.exe", copied / "nssm.exe")
    script = extracted_package / "manage-server.ps1"

    def check():
        return subprocess.run(
            [
                "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-Command", f". '{script}' -Action Validate; Assert-CopiedBundle '{copied}'",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

    result = check()
    assert result.returncode == 0, result.stdout + result.stderr
    (copied / "mes-server.exe").write_bytes(b"changed")
    result = check()
    assert result.returncode != 0
    assert "does not match the package" in result.stderr


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_temporary_log_has_protected_permissions(extracted_package, shell):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not available")
    script = extracted_package / "manage-server.ps1"
    command = (
        f". '{script}' -Action Validate; "
        "$path = New-ProtectedLog; "
        "try { if (-not (Get-Acl -LiteralPath $path).AreAccessRulesProtected) "
        "{ throw 'Log permissions inherit from the parent' } } "
        "finally { Remove-Item -LiteralPath $path -Force }"
    )
    result = subprocess.run(
        [
            shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-Command", command,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_staged_file_is_created_with_protected_acl(tmp_path, shell):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not available")
    script = str(INSTALLER / "manage-server.ps1").replace("'", "''")
    path = str(tmp_path / "stage").replace("'", "''")
    command = (
        f". '{script}' -Action Validate; "
        "$acl = [Security.AccessControl.FileSecurity]::new(); "
        "$acl.SetAccessRuleProtection($true, $false); "
        "$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User; "
        "$rule = [Security.AccessControl.FileSystemAccessRule]::new("
        "$sid, [Security.AccessControl.FileSystemRights]::FullControl, "
        "[Security.AccessControl.AccessControlType]::Allow); "
        "$acl.AddAccessRule($rule); "
        f"$stream = New-FileWithSecurity '{path}' $acl ([IO.FileShare]::None); "
        "try { $stream.WriteByte(42) } finally { $stream.Dispose() }; "
        f"$actual = Get-Acl -LiteralPath '{path}'; "
        "if (-not $actual.AreAccessRulesProtected -or $actual.Access.Count -ne 1 -or "
        "$actual.Access[0].IdentityReference.Translate("
        "[Security.Principal.SecurityIdentifier]) -ne $sid) "
        "{ throw 'File ACL does not match the requested protection' }"
    )
    result = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "stage").read_bytes() == b"*"


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_checker_uses_current_powershell(extracted_package, shell):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not available")
    (extracted_package / "check-server.ps1").write_text(
        "param($Check, $ConfigDir)\nexit 23\n", encoding="utf-8"
    )
    script = extracted_package / "manage-server.ps1"
    result = subprocess.run(
        [
            shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-Command", f". '{script}' -Action Validate; Invoke-Check 'PortFree'",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode != 0
    assert "exit code 23" in result.stderr, result.stdout + result.stderr


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_directory_is_created_with_protected_acl(extracted_package, tmp_path, shell):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not available")
    script = extracted_package / "manage-server.ps1"
    directory = tmp_path / "protected"
    command = (
        f". '{script}' -Action Validate; "
        "$acl = [Security.AccessControl.DirectorySecurity]::new(); "
        "$acl.SetAccessRuleProtection($true, $false); "
        "$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User; "
        "$rule = [Security.AccessControl.FileSystemAccessRule]::new("
        "$sid, [Security.AccessControl.FileSystemRights]::FullControl, "
        "[Security.AccessControl.AccessControlType]::Allow); "
        "$acl.AddAccessRule($rule); "
        f"New-DirectoryWithSecurity '{directory}' $acl; "
        f"$actual = Get-Acl -LiteralPath '{directory}'; "
        "if (-not $actual.AreAccessRulesProtected -or $actual.Access.Count -ne 1 -or "
        "$actual.Access[0].IdentityReference.Translate("
        "[Security.Principal.SecurityIdentifier]) -ne $sid) "
        "{ throw 'Directory ACL does not match the requested protection' }"
    )
    result = subprocess.run(
        [
            shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-Command", command,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_command_failure_reports_exit_code(extracted_package, tmp_path):
    script = extracted_package / "manage-server.ps1"
    output = tmp_path / "command.log"
    command = (
        f". '{script}' -Action Validate; "
        f"Invoke-Checked (Join-Path $PSHOME 'powershell.exe') "
        f"@('-NoProfile', '-NonInteractive', '-Command', 'exit 7') 'Test command' '{output}'"
    )
    result = subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-Command", command,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode != 0
    assert "exit code 7" in result.stderr
    assert output.exists()


def test_root_builder_packages_bundle_and_refuses_overwrite(extracted_package, tmp_path):
    output = tmp_path / "installer.zip"
    arguments = (
        "-BundleDir", extracted_package / "bundle",
        "-NssmPath", extracted_package / "nssm.exe",
        "-Version", "1.2.3",
        "-OutputPath", output,
    )
    result = powershell(ROOT / "build-windows-installer.ps1", *arguments)
    assert result.returncode == 0, result.stdout + result.stderr
    with zipfile.ZipFile(output) as archive:
        assert archive.read("version.txt") == b"1.2.3"
        assert "manage-server.ps1" in archive.namelist()

    original = output.read_bytes()
    result = powershell(ROOT / "build-windows-installer.ps1", *arguments)
    assert result.returncode != 0
    assert "Output already exists" in result.stderr
    assert output.read_bytes() == original


def test_root_builder_help_requires_no_prerequisites():
    result = powershell(ROOT / "build-windows-installer.ps1", "-Help")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "-NssmPath" in result.stdout
    assert "-OutputPath" in result.stdout


def test_root_builder_defaults_to_project_version(extracted_package, tmp_path):
    output = tmp_path / "installer.zip"
    result = powershell(
        ROOT / "build-windows-installer.ps1",
        "-BundleDir", extracted_package / "bundle",
        "-NssmPath", extracted_package / "nssm.exe",
        "-OutputPath", output,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    with (ROOT / "server" / "pyproject.toml").open("rb") as project:
        version = tomllib.load(project)["project"]["version"]
    with zipfile.ZipFile(output) as archive:
        assert archive.read("version.txt").decode("ascii") == version
