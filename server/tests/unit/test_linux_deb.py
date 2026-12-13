import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib
from unittest.mock import Mock

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Debian packaging is Linux-only")
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_linux_deb.py"
spec = importlib.util.spec_from_file_location("build_linux_deb", SCRIPT)
assert spec is not None and spec.loader is not None
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


@pytest.fixture
def bundle(tmp_path):
    directory = tmp_path / "bundle"
    directory.mkdir()
    executable = directory / "mes-server"
    executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    executable.chmod(0o755)
    (directory / "runtime.so").write_bytes(b"runtime")
    (directory / "runtime-link.so").symlink_to("runtime.so")
    return directory


def test_deb_contains_safe_permissions_symlinks_and_control_scripts(tmp_path, bundle):
    if not shutil.which("dpkg-deb"):
        pytest.skip("dpkg-deb is not available")
    package = tmp_path / "output" / "mes-ai-server.deb"
    previous_umask = os.umask(0o077)
    try:
        builder.build_package(bundle, package, "1.2.3", "2.43")
    finally:
        os.umask(previous_umask)
    data = tmp_path / "data"
    control = tmp_path / "control"
    subprocess.run(["dpkg-deb", "--extract", str(package), str(data)], check=True)
    subprocess.run(["dpkg-deb", "--control", str(package), str(control)], check=True)
    executable = data / "opt" / "mes-ai" / "mes-server" / "mes-server"
    link = executable.parent / "runtime-link.so"
    assert executable.stat().st_mode & 0o777 == 0o755
    assert (data / "opt").stat().st_mode & 0o777 == 0o755
    assert (data / "usr" / "lib").stat().st_mode & 0o777 == 0o755
    assert link.is_symlink() and link.read_bytes() == b"runtime"
    assert not list(data.rglob(".env"))
    assert (control / "postinst").stat().st_mode & 0o777 == 0o755
    assert b"\r" not in (control / "postinst").read_bytes()
    assert "libc6 (>= 2.43)" in (control / "control").read_text()
    subprocess.run([str(control / "preinst"), "upgrade", "1.10.1", "1.10.2"], check=True)


def test_package_never_overwrites_existing_output(tmp_path, bundle):
    output = tmp_path / "existing.deb"
    output.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        builder.build_package(bundle, output, "1.2.3", "2.43")
    assert output.read_bytes() == b"existing"


def test_generated_package_version_upgrades_unrevisioned_build(tmp_path, monkeypatch):
    if not shutil.which("dpkg"):
        pytest.skip("dpkg is not available")
    build_package = Mock()
    with monkeypatch.context() as patch:
        patch.setattr(sys, "argv", ["build_linux_deb.py", "--output-dir", str(tmp_path)])
        patch.setattr(builder.platform, "libc_ver", lambda: ("glibc", "2.43"))
        patch.setattr(builder.platform, "machine", lambda: "x86_64")
        patch.setattr(builder.subprocess, "run", Mock())
        patch.setattr(builder, "build_package", build_package)
        builder.main()
    _, output, version, _ = build_package.call_args.args
    with (builder.SERVER / "pyproject.toml").open("rb") as source:
        original = tomllib.load(source)["project"]["version"]
    subprocess.run(["dpkg", "--compare-versions", version, "gt", original], check=True)
    assert version in output.name


@pytest.mark.parametrize("unsafe", ["secret", "escaping-link"])
def test_unsafe_bundle_is_rejected(tmp_path, bundle, unsafe):
    if unsafe == "secret":
        (bundle / ".env").write_text("private\n")
    else:
        (bundle / "unsafe").symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError):
        builder.stage_bundle(bundle, tmp_path / "staged")


def test_install_refuses_existing_service_account(tmp_path):
    fake = tmp_path / "getent"
    fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake.chmod(0o755)
    script = tmp_path / "preinst"
    builder.install_text(builder.INSTALLER / "preinst", script, 0o755)
    env = dict(os.environ, PATH=str(tmp_path))
    result = subprocess.run([str(script), "install"], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert "account or group already exists" in result.stderr


@pytest.fixture
def maintainer_environment(tmp_path):
    root = tmp_path / "root"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    commands = {
        "systemctl": (
            'printf "%s\\n" "$*" >> "$MES_TEST_CALLS"\n'
            '[ "$*" != "${MES_TEST_FAIL:-}" ] || exit 1\n'
            '[ "$1" != show ] || echo not-found\n'
        ),
        "systemd-sysusers": "exit 0\n",
        "systemd-tmpfiles": (
            'mkdir -p "$MES_TEST_ROOT/etc/mes-ai"\n'
            'chmod 750 "$MES_TEST_ROOT/etc/mes-ai"\n'
            'touch "$MES_TEST_ROOT/etc/mes-ai/.env"\n'
        ),
        "id": 'echo "${MES_TEST_UID:-123}"\n',
        "getent": (
            'case "$1" in\n'
            'passwd) echo "mes-ai:x:${MES_TEST_UID:-123}:456:::" ;;\n'
            'group) echo "mes-ai:x:${MES_TEST_GID:-456}:" ;;\n'
            'esac\n'
        ),
        "stat": (
            'if [ "$2" = %u ]; then echo 0; else exec /usr/bin/stat "$@"; fi\n'
        ),
    }
    for name, body in commands.items():
        command = bin_dir / name
        command.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        command.chmod(0o755)
    env = dict(os.environ, PATH=f"{bin_dir}:/usr/bin:/bin", MES_TEST_ROOT=str(root), MES_TEST_CALLS=str(calls))

    def run(name, *args, **extra_env):
        script = tmp_path / name
        text = (builder.INSTALLER / name).read_text(encoding="utf-8")
        for prefix in ("/etc/", "/run/", "/usr/", "/opt/", "/var/"):
            text = text.replace(prefix, f"{root}{prefix}")
        script.write_text(text, encoding="utf-8", newline="\n")
        script.chmod(0o755)
        return subprocess.run(
            [str(script), *args], env=dict(env, **extra_env), capture_output=True, text=True,
        )

    return root, calls, run


@pytest.mark.parametrize("action,args", [("upgrade", ("1.10.2",)), ("remove", ()), ("failed-upgrade", ("1.10.1", "1.10.2"))])
def test_maintainer_stops_and_disables_before_upgrade_or_removal(maintainer_environment, action, args):
    root, calls, run = maintainer_environment
    (root / "run/systemd/system").mkdir(parents=True)
    result = run("prerm", action, *args)
    assert result.returncode == 0, result.stderr
    assert calls.read_text().splitlines() == [
        "stop mes-ai.service",
        "disable --runtime mes-ai.service",
        "disable mes-ai.service",
    ]


@pytest.mark.parametrize("failure", ["stop mes-ai.service", "disable --runtime mes-ai.service", "disable mes-ai.service"])
def test_maintainer_aborts_on_systemctl_failure(maintainer_environment, failure):
    root, _, run = maintainer_environment
    (root / "run/systemd/system").mkdir(parents=True)
    assert run("prerm", "upgrade", "1.10.2", MES_TEST_FAIL=failure).returncode != 0


def test_failed_upgrade_does_not_bypass_other_versions(maintainer_environment):
    _, calls, run = maintainer_environment
    result = run("prerm", "failed-upgrade", "2.0", "2.1")
    assert result.returncode != 0
    assert not calls.exists()


def test_offline_removal_disables_both_enablement_locations(maintainer_environment):
    _, calls, run = maintainer_environment
    result = run("prerm", "remove")
    assert result.returncode == 0, result.stderr
    assert calls.read_text().splitlines() == [
        "disable --runtime mes-ai.service", "disable mes-ai.service",
    ]


def test_retained_installation_is_reused_and_not_started(maintainer_environment):
    root, calls, run = maintainer_environment
    result = run("postinst", "configure")
    assert result.returncode == 0, result.stderr
    config = root / "etc/mes-ai/.env"
    marker = root / "etc/mes-ai/.mes-ai-managed"
    assert marker.read_text() == "123:456\n"
    assert marker.stat().st_mode & 0o777 == 0o600
    config.write_text("MES_DATABASE_URL=preserved\n")
    assert run("postrm", "purge").returncode == 0
    assert run("preinst", "install").returncode == 0
    assert run("postinst", "configure").returncode == 0
    assert config.read_text() == "MES_DATABASE_URL=preserved\n"
    assert not calls.exists()


def test_retained_installation_rejects_changed_account_and_unsafe_marker(maintainer_environment):
    root, _, run = maintainer_environment
    assert run("postinst", "configure").returncode == 0
    changed = run("preinst", "install", MES_TEST_UID="124")
    assert changed.returncode != 0 and "has changed" in changed.stderr
    marker = root / "etc/mes-ai/.mes-ai-managed"
    marker.chmod(0o666)
    unsafe = run("preinst", "install")
    assert unsafe.returncode != 0 and "ownership is unsafe" in unsafe.stderr


def test_dpkg_legacy_upgrade_remove_purge_and_reinstall(tmp_path, bundle):
    if not shutil.which("unshare") or not shutil.which("dpkg") or not shutil.which("dpkg-deb"):
        pytest.skip("isolated dpkg testing tools are not available")
    probe = subprocess.run(["unshare", "-Ur", "true"], capture_output=True)
    if probe.returncode:
        pytest.skip("unprivileged user namespaces are not available")

    root = tmp_path / "root"
    (root / "var/lib/dpkg").mkdir(parents=True)
    (root / "run/systemd/system").mkdir(parents=True)
    (root / "usr/bin").mkdir(parents=True)
    (root / "bin").mkdir()

    def copy_executable(path):
        executable = Path(path)
        paths = [executable]
        dependencies = subprocess.run(["ldd", str(executable)], capture_output=True, text=True, check=True)
        paths.extend(Path(match) for match in re.findall(r"(/[^\s()]+)", dependencies.stdout))
        for source in paths:
            target = root / source.relative_to("/")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)

    for path in ("/bin/sh", "/usr/bin/stat", "/usr/bin/cat", "/usr/bin/cut",
                 "/usr/bin/mkdir", "/usr/bin/chmod", "/usr/bin/touch"):
        copy_executable(path)

    fakes = {
        "getent": (
            '[ -f /account ] || exit 2\n'
            'case "$1" in passwd) echo "mes-ai:x:123:456:::" ;; '
            'group) echo "mes-ai:x:456:" ;; esac\n'
        ),
        "id": '[ -f /account ] || exit 1\necho 123\n',
        "systemd-sysusers": "touch /account\n",
        "systemd-tmpfiles": "mkdir -p /etc/mes-ai\nchmod 750 /etc/mes-ai\ntouch /etc/mes-ai/.env\n",
        "systemctl": (
            'printf "%s\\n" "$*" >> /calls\n'
            '[ "$1" != show ] || echo not-found\n'
        ),
    }
    for name, body in fakes.items():
        path = root / "usr/bin" / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)

    old_package = tmp_path / "old.deb"
    new_package = tmp_path / "new.deb"
    builder.build_package(bundle, old_package, "1.10.1", "2.0")
    builder.build_package(bundle, new_package, "1.10.1-1", "2.0")
    old_stage = tmp_path / "old-stage"
    subprocess.run(["dpkg-deb", "-R", str(old_package), str(old_stage)], check=True)
    (old_stage / "DEBIAN/prerm").write_text(
        '#!/bin/sh\n[ "$1" != upgrade ] || { echo "legacy upgrade refused" >&2; exit 1; }\n'
    )
    (old_stage / "DEBIAN/postinst").write_text(
        '#!/bin/sh\nset -e\nif [ "$1" = configure ]; then\n'
        'systemd-sysusers\nsystemd-tmpfiles\nfi\n'
    )
    old_package.unlink()
    subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(old_stage), str(old_package)], check=True)

    def dpkg(*arguments):
        result = subprocess.run(
            ["unshare", "-Ur", "dpkg", f"--root={root}", "--force-depends", *map(str, arguments)],
            capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result

    dpkg("--install", old_package)
    config = root / "etc/mes-ai/.env"
    config.write_text("MES_DATABASE_URL=preserved\n")
    plugin = root / "var/lib/mes-ai/plugins/example.py"
    plugin.parent.mkdir(parents=True)
    plugin.write_text("preserved plugin\n")
    log = root / "var/log/mes-ai/server.log"
    log.parent.mkdir(parents=True)
    log.write_text("preserved log\n")
    result = dpkg("--install", new_package)
    assert "legacy upgrade refused" in result.stderr
    assert config.read_text() == "MES_DATABASE_URL=preserved\n"
    assert (root / "etc/mes-ai/.mes-ai-managed").read_text() == "123:456\n"
    assert (root / "calls").read_text().splitlines()[-4:] == [
        "stop mes-ai.service", "disable --runtime mes-ai.service",
        "disable mes-ai.service", "daemon-reload",
    ]

    dpkg("--remove", "mes-ai-server")
    dpkg("--purge", "mes-ai-server")
    assert config.read_text() == "MES_DATABASE_URL=preserved\n"
    assert plugin.read_text() == "preserved plugin\n"
    assert log.read_text() == "preserved log\n"
    assert (root / "account").exists()
    dpkg("--install", new_package)
    assert config.read_text() == "MES_DATABASE_URL=preserved\n"
    dpkg("--purge", "mes-ai-server")
    assert config.read_text() == "MES_DATABASE_URL=preserved\n"
    assert plugin.read_text() == "preserved plugin\n"
    assert log.read_text() == "preserved log\n"
    assert not any(line.startswith(("start ", "enable ")) for line in (root / "calls").read_text().splitlines())
