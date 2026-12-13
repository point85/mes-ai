from types import SimpleNamespace

import pytest

from mes import database_preflight


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql+asyncpg://user:secret@host/db", "asyncpg"),
        ("oracle+oracledb://user:secret@host/db", "oracledb"),
    ],
)
def test_non_odbc_databases_do_not_require_sql_server_driver(monkeypatch, url, expected):
    imports = []
    monkeypatch.setattr(database_preflight, "import_module", lambda name: imports.append(name))
    database_preflight.check_database_driver(url)
    assert imports == [expected]


@pytest.mark.parametrize("dialect", ["mssql+aioodbc", "mssql+pyodbc"])
def test_sql_server_requires_the_exact_registered_driver(monkeypatch, dialect):
    monkeypatch.setattr(
        database_preflight,
        "import_module",
        lambda name: SimpleNamespace(drivers=lambda: ["ODBC Driver 18 for SQL Server"]),
    )
    base = f"{dialect}://user:secret@host/db?driver=ODBC+Driver+"
    database_preflight.check_database_driver(base + "18+for+SQL+Server")
    with pytest.raises(database_preflight.DatabaseDriverError, match="not registered") as exc:
        database_preflight.check_database_driver(base + "17+for+SQL+Server")
    assert "secret" not in str(exc.value)


@pytest.mark.parametrize(
    "url",
    [
        "mssql+aioodbc://user:secret@host/db",
        "mssql+aioodbc://user:secret@dsn",
        "mssql+aioodbc:///?odbc_connect=DSN%3Dname",
    ],
)
def test_unsupported_sql_server_driver_configuration_fails_explicitly(monkeypatch, url):
    monkeypatch.setattr(database_preflight, "import_module", lambda name: SimpleNamespace())
    with pytest.raises(database_preflight.DatabaseDriverError, match="named driver") as exc:
        database_preflight.check_database_driver(url)
    assert "secret" not in str(exc.value)


def test_missing_python_driver_is_reported(monkeypatch):
    def missing(name):
        raise ImportError("module unavailable")

    monkeypatch.setattr(database_preflight, "import_module", missing)
    with pytest.raises(database_preflight.DatabaseDriverError, match="asyncpg"):
        database_preflight.check_database_driver("postgresql+asyncpg://user:secret@host/db")


def test_missing_native_odbc_library_is_reported(monkeypatch):
    def missing(name):
        raise ImportError("libodbc.so.2: cannot open shared object file")

    monkeypatch.setattr(database_preflight, "import_module", missing)
    with pytest.raises(database_preflight.DatabaseDriverError, match="libodbc"):
        database_preflight.check_database_driver(
            "mssql+aioodbc://user:secret@host/db?driver=ODBC+Driver+18+for+SQL+Server"
        )


def test_missing_async_sql_server_driver_is_reported(monkeypatch):
    def missing(name):
        if name == "aioodbc":
            raise ImportError("module unavailable")
        return SimpleNamespace(drivers=lambda: ["ODBC Driver 18 for SQL Server"])

    monkeypatch.setattr(database_preflight, "import_module", missing)
    with pytest.raises(database_preflight.DatabaseDriverError, match="aioodbc"):
        database_preflight.check_database_driver(
            "mssql+pyodbc://user:secret@host/db?driver=ODBC+Driver+18+for+SQL+Server"
        )


@pytest.mark.parametrize(
    "url",
    ["not-a-url-with-secret", "postgresql+asyncpg://user:pass@host:secret/db"],
)
def test_invalid_database_url_does_not_expose_credentials(url):
    with pytest.raises(database_preflight.DatabaseDriverError) as exc:
        database_preflight.check_database_driver(url)
    assert "secret" not in str(exc.value)
