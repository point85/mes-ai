import os
from pathlib import Path
import subprocess
import sys

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux installer build")
ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "build-linux-installer.sh"


@pytest.fixture
def tools(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("cat", "dirname", "uname"):
        (bin_dir / name).symlink_to(f"/usr/bin/{name}")
    for name in ("dpkg-deb", "gcc", "make"):
        command = bin_dir / name
        command.write_text("#!/bin/sh\nexit 0\n")
        command.chmod(0o755)
    java = tmp_path / "jdk with spaces" / "bin" / "javac"
    java.parent.mkdir(parents=True)
    java.write_text("#!/bin/sh\nexit 0\n")
    java.chmod(0o755)
    maven = bin_dir / "mvn"
    maven.write_text(
        '#!/bin/sh\nprintf "Java version: %s, vendor: Test, runtime: %s\\n" '
        '"${MES_TEST_JAVA_VERSION:-21.0.1}" "$MES_TEST_JAVA_HOME"\n'
    )
    maven.chmod(0o755)
    python = bin_dir / "python-test"
    python.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$@" >> "$MES_TEST_CALLS"\n'
        'if [ "$1" = -m ] && [ "${MES_TEST_PIP_FAIL:-0}" = 1 ]; then exit 1; fi\n'
        'case "$1" in *build_linux_deb.py) exit "${MES_TEST_BUILD_STATUS:-0}" ;; esac\n'
    )
    python.chmod(0o755)
    calls = tmp_path / "calls"
    env = dict(
        os.environ,
        PATH=str(bin_dir),
        MES_TEST_JAVA_HOME=str(java.parent.parent),
        MES_TEST_CALLS=str(calls),
    )
    env.pop("VIRTUAL_ENV", None)
    return python, calls, env


def run_script(arguments, env, cwd):
    return subprocess.run(
        ["/bin/bash", str(SCRIPT), *map(str, arguments)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_missing_python_fails_before_build(tools, tmp_path):
    _, calls, env = tools
    missing = tmp_path / "missing-python"
    result = run_script(["--python", missing], env, tmp_path)
    assert result.returncode != 0
    assert f"Python executable not found: {missing}" in result.stderr
    assert not calls.exists()


@pytest.mark.parametrize("arguments", [[], ["--help"], ["-h"]])
def test_help_explains_options_without_running_build(tools, tmp_path, arguments):
    _, calls, env = tools
    result = run_script(arguments, env, tmp_path)
    assert result.returncode == 0, result.stderr
    assert "build-linux-installer.sh" in result.stdout
    assert "Required arguments:" in result.stdout
    for option in ("--build", "--python", "--output-dir", "--check-only", "--help"):
        assert option in result.stdout
    assert "Examples" in result.stdout
    assert not calls.exists()


def test_build_and_check_only_are_mutually_exclusive(tools, tmp_path):
    _, calls, env = tools
    result = run_script(["--build", "--check-only"], env, tmp_path)
    assert result.returncode != 0
    assert "cannot be combined" in result.stderr
    assert not calls.exists()


def test_build_flag_uses_default_python_and_output(tools, tmp_path):
    python, calls, env = tools
    (Path(env["PATH"]) / "python3").symlink_to(python)
    result = run_script(["--build"], env, tmp_path)
    assert result.returncode == 0, result.stderr
    assert calls.read_text().splitlines()[-3:] == [
        str(ROOT / "server/scripts/build_linux_deb.py"),
        "--output-dir",
        str(ROOT / "server/dist/linux-deb"),
    ]


def test_missing_active_venv_is_not_silently_ignored(tools, tmp_path):
    _, calls, env = tools
    env["VIRTUAL_ENV"] = str(tmp_path / "missing-venv")
    result = run_script(["--build"], env, tmp_path)
    assert result.returncode != 0
    assert "Python executable not found" in result.stderr
    assert not calls.exists()


def test_missing_build_tool_is_reported(tools, tmp_path):
    python, calls, env = tools
    (Path(env["PATH"]) / "mvn").unlink()
    result = run_script(["--python", python], env, tmp_path)
    assert result.returncode != 0
    assert "Required build tool not found: mvn" in result.stderr
    assert not calls.exists()


@pytest.mark.parametrize("version,remove_javac", [("11.0.2", False), ("21.0.1", True)])
def test_maven_must_use_jdk_17_or_newer(tools, tmp_path, version, remove_javac):
    python, calls, env = tools
    env["MES_TEST_JAVA_VERSION"] = version
    if remove_javac:
        (Path(env["MES_TEST_JAVA_HOME"]) / "bin/javac").unlink()
    result = run_script(["--python", python], env, tmp_path)
    assert result.returncode != 0
    assert "Maven must use a JDK 17 or newer" in result.stderr
    assert "build_linux_deb.py" not in calls.read_text()


def test_build_forwards_arguments_and_propagates_errors(tools, tmp_path):
    python, calls, env = tools
    env["MES_TEST_BUILD_STATUS"] = "7"
    output = tmp_path / "output with spaces"
    result = run_script(["--python", python, "--output-dir", output], env, tmp_path)
    assert result.returncode == 7
    assert calls.read_text().splitlines()[-3:] == [
        str(ROOT / "server/scripts/build_linux_deb.py"), "--output-dir", str(output),
    ]
    assert not output.exists()


def test_check_only_does_not_build(tools, tmp_path):
    python, calls, env = tools
    result = run_script(["--python", python, "--check-only"], env, tmp_path)
    assert result.returncode == 0, result.stderr
    assert "prerequisites passed" in result.stdout
    assert "build_linux_deb.py" not in calls.read_text()


def test_pip_check_failure_prevents_build(tools, tmp_path):
    python, calls, env = tools
    env["MES_TEST_PIP_FAIL"] = "1"
    result = run_script(["--python", python], env, tmp_path)
    assert result.returncode != 0
    assert "inconsistent or missing dependencies" in result.stderr
    assert "build_linux_deb.py" not in calls.read_text()


def test_missing_python_packages_are_reported(tools, tmp_path):
    _, _, env = tools
    venv = tmp_path / "empty-venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    result = run_script(["--python", venv / "bin/python", "--check-only"], env, tmp_path)
    assert result.returncode != 0
    assert "Missing build dependency" in result.stderr
    assert "server[linux-bundle]" in result.stderr


def test_dependency_check_detects_missing_extra_dependencies(tmp_path):
    if sys.version_info < (3, 12):
        pytest.skip("Python 3.12 or newer is required")
    pytest.importorskip("packaging")
    check = SCRIPT.read_text().split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    project = tmp_path / "pyproject.toml"
    project.write_text(
        '[project]\nname = "mes-test-build"\nrequires-python = ">=3.12"\n'
        'dependencies = []\n[project.optional-dependencies]\n'
        'linux-bundle = ["mes-test-protocol[serial]>=1"]\n'
    )
    metadata = tmp_path / "mes_test_protocol-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text(
        "Metadata-Version: 2.3\nName: mes-test-protocol\nVersion: 1.0\n"
        "Provides-Extra: serial\n"
        'Requires-Dist: mes-test-serial-dependency>=1; extra == "serial"\n'
    )
    (tmp_path / "pyodbc.py").write_text("")
    env = dict(os.environ, PYTHONPATH=str(tmp_path))

    def run_check():
        return subprocess.run(
            [sys.executable, "-c", check, str(project)],
            capture_output=True, text=True, env=env, timeout=30,
        )

    result = run_check()
    assert result.returncode != 0
    assert "mes-test-serial-dependency" in result.stderr
    dependency = tmp_path / "mes_test_serial_dependency-1.0.dist-info"
    dependency.mkdir()
    (dependency / "METADATA").write_text(
        "Metadata-Version: 2.3\nName: mes-test-serial-dependency\nVersion: 1.0\n"
    )
    assert run_check().returncode == 0
