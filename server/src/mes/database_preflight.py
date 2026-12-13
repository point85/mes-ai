"""Check the database driver needed by a packaged Linux server."""

from importlib import import_module

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class DatabaseDriverError(ValueError):
    """The configured database driver cannot be verified."""


def check_database_driver(database_url: str) -> None:
    try:
        url = make_url(database_url)
    except (ArgumentError, ValueError) as exc:
        raise DatabaseDriverError("MES_DATABASE_URL is not a valid SQLAlchemy URL") from exc

    modules = {
        "postgresql+asyncpg": ("asyncpg",),
        "oracle+oracledb": ("oracledb",),
        "mssql+aioodbc": ("aioodbc", "pyodbc"),
        "mssql+pyodbc": ("aioodbc", "pyodbc"),
    }
    required_modules = modules.get(url.drivername)
    if required_modules is None:
        raise DatabaseDriverError(
            "Use postgresql+asyncpg, oracle+oracledb, mssql+aioodbc, or mssql+pyodbc"
        )

    loaded_modules = {}
    for module_name in required_modules:
        try:
            loaded_modules[module_name] = import_module(module_name)
        except (ImportError, OSError) as exc:
            raise DatabaseDriverError(f"Cannot load the required {module_name} driver: {exc}") from exc

    if url.drivername.startswith("mssql+"):
        driver = url.query.get("driver")
        if (
            not isinstance(driver, str)
            or not driver.strip()
            or "odbc_connect" in url.query
            or "dsn" in url.query
            or (url.host and not url.database)
        ):
            raise DatabaseDriverError(
                "SQL Server requires a named driver in the URL's driver query parameter; "
                "DSN and odbc_connect URLs are not supported by this check"
            )
        if driver not in loaded_modules["pyodbc"].drivers():
            raise DatabaseDriverError(
                "The configured SQL Server ODBC driver is not registered; "
                "install the driver named in MES_DATABASE_URL"
            )
