import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import mssql, oracle, postgresql
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from mes.core.physical_model.service import PhysicalModelService
from mes.database_url import async_database_url, uses_async_driver


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql+asyncpg://user:pass@localhost/db", True),
        ("mssql+aioodbc://user:pass@localhost/db", True),
        ("mssql+pyodbc://user:pass@localhost/db", False),
        ("oracle+oracledb://user:pass@localhost/db", True),
        ("sqlite+aiosqlite://", True),
        ("sqlite://", False),
    ],
)
def test_migration_driver_detection(url, expected):
    assert uses_async_driver(url) is expected


def test_legacy_mssql_url_preserves_credentials_and_options():
    original = make_url(
        "mssql+pyodbc://user:p%40ss%25word@localhost:1433/db"
        "?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes"
    )
    converted = async_database_url(original.render_as_string(hide_password=False))
    assert converted == original.set(drivername="mssql+aioodbc")


@pytest.mark.parametrize(
    ("dependency", "url"),
    [
        ("asyncpg", "postgresql+asyncpg://user:pass@localhost/db"),
        ("aioodbc", "mssql+pyodbc://user:pass@localhost/db?driver=ODBC+Driver+18+for+SQL+Server"),
        ("oracledb", "oracle+oracledb://user:pass@localhost:1521/?service_name=FREEPDB1"),
    ],
)
def test_api_can_construct_async_engine_without_connecting(dependency, url):
    pytest.importorskip(dependency)
    engine = create_async_engine(async_database_url(url))
    assert engine.dialect.is_async


@pytest.mark.parametrize(
    ("dependency", "url", "schema", "type_name"),
    [
        ("asyncpg", "postgresql+asyncpg://user:pass@localhost/db", "", "JSON"),
        ("aioodbc", "mssql+aioodbc://user:pass@localhost/db", "dbo", "NVARCHAR(max)"),
        ("oracledb", "oracle+oracledb://user:pass@localhost/db", "", "JSON"),
    ],
)
def test_baseline_migration_generates_json_columns(tmp_path, dependency, url, schema, type_name):
    pytest.importorskip(dependency)
    server_dir = Path(__file__).resolve().parents[2]
    script = """
import argparse
import io
from pathlib import Path
import sys
from alembic import command
from alembic.config import Config

root = Path(sys.argv[1])
output = io.StringIO()
config = Config(str(root / "alembic.ini"), output_buffer=output)
config.set_main_option("script_location", str(root / "alembic").replace("%", "%%"))
config.cmd_opts = argparse.Namespace(x=[f"offline_schema={sys.argv[2]}"] if sys.argv[2] else [])
command.upgrade(config, "4b608427bd14", sql=True)
sql = output.getvalue()
assert f"states {sys.argv[3]} NOT NULL" in sql
assert f"parameter_values {sys.argv[3]} NOT NULL" in sql
"""
    env = os.environ.copy()
    env["MES_DATABASE_URL"] = url
    env["PYTHONPATH"] = os.pathsep.join(
        [str(server_dir / "src"), env.get("PYTHONPATH", "")]
    )
    subprocess.run(
        [sys.executable, "-c", script, str(server_dir), schema, type_name],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("dialect", [mssql.dialect(), oracle.dialect(), postgresql.dialect()])
async def test_active_site_lookup_compiles_for_each_database(dialect):
    import mes.main  # noqa: F401

    session = AsyncMock()
    session.execute.return_value = MagicMock()
    session.execute.return_value.scalar_one_or_none.return_value = object()
    await PhysicalModelService.get_site(session, uuid4())

    statement = session.execute.await_args.args[0]
    sql = str(statement.compile(dialect=dialect)).lower()
    assert "is_active is 1" not in sql
    assert "is_active =" in sql


def _migration(name: str):
    path = Path(__file__).resolve().parents[2] / "alembic" / "versions" / name
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("dialect", [mssql.dialect(), oracle.dialect()])
def test_quality_backfill_compiles_boolean_case(dialect):
    output = io.StringIO()
    context = MigrationContext.configure(
        dialect=dialect, opts={"as_sql": True, "output_buffer": output},
    )
    with Operations.context(context):
        _migration("20261203_0002_supplier_quality_report.py").upgrade()
    sql = output.getvalue().upper()
    assert "CASE WHEN EXISTS" in sql
    assert "THEN 1 ELSE 0 END" in sql


@pytest.mark.parametrize("dialect", [mssql.dialect(), oracle.dialect()])
def test_reporting_views_compile_non_native_boolean_predicates(dialect):
    dialect.supports_native_boolean = False
    output = io.StringIO()
    context = MigrationContext.configure(
        dialect=dialect, opts={"as_sql": True, "output_buffer": output},
    )
    with Operations.context(context):
        _migration("20260708_0001_rt_performance_indexes_and_views.py").upgrade()
    sql = output.getvalue().upper()
    assert "WHERE E.IS_ACTIVE = 1" in sql
    assert "WHERE  IS_ACTIVE = TRUE" not in sql


@pytest.mark.parametrize(
    ("dialect", "expected"),
    [
        (mssql.dialect(), "ON areas (code) WHERE is_active = 1"),
        (oracle.dialect(), "ON areas (CASE WHEN is_active = 1 THEN code END)"),
    ],
)
def test_active_code_index_keeps_soft_deleted_codes_reusable(dialect, expected):
    dialect.supports_native_boolean = False
    output = io.StringIO()
    context = MigrationContext.configure(
        dialect=dialect, opts={"as_sql": True, "output_buffer": output},
    )
    with Operations.context(context):
        _migration("20261209_0001_active_code_indexes.py").upgrade()
    sql = output.getvalue()
    assert expected in sql
    assert sql.index("CREATE UNIQUE INDEX ux_areas_active") < sql.index("DROP INDEX")


def test_index_downgrade_checks_all_tables_before_changing_indexes(monkeypatch):
    migration = _migration("20261209_0001_active_code_indexes.py")
    context = MagicMock(as_sql=False)
    context.dialect.name = "mssql"
    connection = MagicMock()
    connection.execute.return_value.first.side_effect = [None, ("duplicate",)]
    create_index = MagicMock()
    monkeypatch.setattr(migration.op, "get_context", lambda: context)
    monkeypatch.setattr(migration.op, "get_bind", lambda: connection)
    monkeypatch.setattr(migration.op, "create_index", create_index)

    with pytest.raises(RuntimeError, match="duplicate codes exist in data_definitions"):
        migration.downgrade()
    create_index.assert_not_called()
