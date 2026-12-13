import os
from pathlib import Path

import pytest

from mes import server_cli


def test_missing_configuration_is_an_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["mes-server", "--config-dir", str(tmp_path), "serve"])
    with pytest.raises(SystemExit) as exc:
        server_cli.main()
    assert exc.value.code == 2
    assert "configuration file not found" in capsys.readouterr().err


def test_migration_uses_packaged_paths_and_configuration(tmp_path, monkeypatch):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / ".env").write_text("MES_DATABASE_URL=sqlite+aiosqlite:///test.db\n", encoding="utf-8")
    bundle_dir = tmp_path / "bundle"
    bundle_dir.mkdir()
    calls = []
    monkeypatch.setattr("sys.frozen", True, raising=False)
    monkeypatch.setattr("sys._MEIPASS", str(bundle_dir), raising=False)
    monkeypatch.setenv("MES_CONFIG_FILE", "")
    monkeypatch.delenv("MES_PLUGIN_DIR", raising=False)
    monkeypatch.setattr(
        "sys.argv", ["mes-server", "--config-dir", str(config_dir), "migrate"]
    )
    monkeypatch.setattr("alembic.command.upgrade", lambda cfg, rev: calls.append((cfg, rev)))
    monkeypatch.chdir(tmp_path)

    server_cli.main()

    cfg, revision = calls[0]
    assert revision == "head"
    assert cfg.config_file_name == str(bundle_dir / "alembic.ini")
    assert cfg.get_main_option("script_location") == str(bundle_dir / "alembic")
    assert cfg.get_main_option("sourceless") == "true"
    assert Path.cwd() == config_dir
    assert Path(os.environ["MES_CONFIG_FILE"]) == config_dir / ".env"


@pytest.mark.parametrize("configured", [False, True])
def test_frozen_plugin_directory_respects_config(tmp_path, monkeypatch, configured):
    value = "MES_DATABASE_URL=sqlite+aiosqlite:///test.db\n"
    if configured:
        value += "MES_PLUGIN_DIR=custom-plugins\n"
    (tmp_path / ".env").write_text(value, encoding="utf-8")
    bundle_dir = tmp_path / "bundle"
    monkeypatch.setattr("sys.frozen", True, raising=False)
    monkeypatch.setattr("sys._MEIPASS", str(bundle_dir), raising=False)
    monkeypatch.delenv("MES_PLUGIN_DIR", raising=False)
    monkeypatch.setattr("sys.argv", ["mes-server", "--config-dir", str(tmp_path), "serve"])
    monkeypatch.setattr("uvicorn.run", lambda *args, **kwargs: None)
    monkeypatch.chdir(tmp_path)

    server_cli.main()

    if configured:
        assert "MES_PLUGIN_DIR" not in os.environ
    else:
        assert os.environ["MES_PLUGIN_DIR"] == str(bundle_dir / "plugins" / "system")


def test_serve_starts_uvicorn(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("MES_DATABASE_URL=sqlite+aiosqlite:///test.db\n", encoding="utf-8")
    calls = []
    monkeypatch.setenv("MES_CONFIG_FILE", "")
    monkeypatch.setattr(
        "sys.argv",
        ["mes-server", "--config-dir", str(tmp_path), "serve", "--port", "9000"],
    )
    monkeypatch.setattr("uvicorn.run", lambda *args, **kwargs: calls.append((args, kwargs)))
    monkeypatch.chdir(tmp_path)
    server_cli.main()
    assert calls == [(("mes.main:app",), {"host": "0.0.0.0", "port": 9000, "loop": "asyncio"})]


def test_missing_database_url_is_an_error(tmp_path, monkeypatch, capsys):
    (tmp_path / ".env").write_text("", encoding="utf-8")
    monkeypatch.delenv("MES_DATABASE_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["mes-server", "--config-dir", str(tmp_path), "serve"])
    with pytest.raises(SystemExit) as exc:
        server_cli.main()
    assert exc.value.code == 2
    assert "MES_DATABASE_URL must be set" in capsys.readouterr().err


def test_check_db_uses_effective_url_without_printing_credentials(tmp_path, monkeypatch, capsys):
    (tmp_path / ".env").write_text(
        "MES_DATABASE_URL=postgresql+asyncpg://user:secret@host/db\n", encoding="utf-8"
    )
    monkeypatch.delenv("MES_DATABASE_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["mes-server", "--config-dir", str(tmp_path), "check-db"])
    calls = []
    monkeypatch.setattr("mes.database_preflight.check_database_driver", calls.append)
    monkeypatch.chdir(tmp_path)

    server_cli.main()

    assert calls == ["postgresql+asyncpg://user:secret@host/db"]
    assert "secret" not in capsys.readouterr().out


def test_empty_environment_database_url_does_not_fall_back_to_file(tmp_path, monkeypatch, capsys):
    (tmp_path / ".env").write_text("MES_DATABASE_URL=postgresql+asyncpg://host/db\n")
    monkeypatch.setenv("MES_DATABASE_URL", "")
    monkeypatch.setattr("sys.argv", ["mes-server", "--config-dir", str(tmp_path), "check-db"])
    with pytest.raises(SystemExit):
        server_cli.main()
    assert "MES_DATABASE_URL must be set" in capsys.readouterr().err


def test_check_db_reports_missing_driver_without_credentials(tmp_path, monkeypatch, capsys):
    (tmp_path / ".env").write_text(
        "MES_DATABASE_URL=mssql+aioodbc://user:secret@host/db?driver=Missing\n"
    )
    monkeypatch.delenv("MES_DATABASE_URL", raising=False)
    monkeypatch.setattr("sys.argv", ["mes-server", "--config-dir", str(tmp_path), "check-db"])
    monkeypatch.setattr("mes.database_preflight.import_module", lambda name: type(
        "FakeODBC", (), {"drivers": staticmethod(lambda: [])}
    )())
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        server_cli.main()
    error = capsys.readouterr().err
    assert "not registered" in error
    assert "secret" not in error
