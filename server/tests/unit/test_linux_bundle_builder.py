import importlib.util
import sys
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_server_bundle.py"
spec = importlib.util.spec_from_file_location("build_server_bundle", SCRIPT)
assert spec is not None and spec.loader is not None
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def linux_host(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(builder.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(builder.struct, "calcsize", lambda _: 8)
    monkeypatch.setattr(sys, "argv", ["build_linux_bundle.py", "--dist-dir", str(tmp_path)])


def test_linux_bundle_rejects_non_x86_64(monkeypatch, tmp_path, capsys):
    linux_host(monkeypatch, tmp_path)
    monkeypatch.setattr(builder.platform, "machine", lambda: "aarch64")
    with pytest.raises(SystemExit):
        builder.main("linux")
    assert "Linux x86-64" in capsys.readouterr().err
    assert not (tmp_path / "mes-server").exists()


def test_linux_bundle_requires_loadable_odbc(monkeypatch, tmp_path, capsys):
    linux_host(monkeypatch, tmp_path)

    def missing_odbc(name):
        raise ImportError("libodbc.so.2: cannot open shared object file")

    monkeypatch.setattr(builder.importlib, "import_module", missing_odbc)
    with pytest.raises(SystemExit):
        builder.main("linux")
    assert "libodbc2" in capsys.readouterr().err
    assert not (tmp_path / "mes-server").exists()


def test_linux_bundle_uses_staged_resources(monkeypatch, tmp_path):
    linux_host(monkeypatch, tmp_path)
    monkeypatch.setattr(builder.importlib, "import_module", lambda name: None)
    monkeypatch.setattr(builder, "stage_resources", lambda stage: {"grpcio"})
    calls = []
    monkeypatch.setattr(builder.subprocess, "run", lambda command, **kwargs: calls.append(command))

    builder.main("linux")

    assert len(calls) == 1
    command = calls[0]
    assert "--onedir" in command
    assert command[command.index("--distpath") + 1] == str(tmp_path.resolve())
    assert "grpcio" in command
    assert any("plugins" in item for item in command)
    assert any("alembic" in item for item in command)
