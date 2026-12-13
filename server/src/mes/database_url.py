"""Database URL handling shared by the API and migrations."""

from sqlalchemy.engine import URL, make_url


def async_database_url(url: str) -> URL:
    """Translate the legacy SQL Server URL to its asyncio-compatible driver."""
    parsed = make_url(url)
    if parsed.drivername == "mssql+pyodbc":
        return parsed.set(drivername="mssql+aioodbc")
    return parsed


def uses_async_driver(url: str) -> bool:
    """Identify whether SQLAlchemy selects an async dialect for this URL."""
    return make_url(url).get_dialect(_is_async=True).is_async
