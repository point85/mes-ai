"""Preserve active-code uniqueness on SQL Server and Oracle."""

from alembic import op
import sqlalchemy as sa

revision = "20261209_0001"
down_revision = "20261207_0001"
branch_labels = None
depends_on = None

_TABLES = (
    "areas",
    "data_definitions",
    "dispositions",
    "equipment",
    "equipment_classes",
    "production_lines",
    "sites",
    "storage_locations",
    "work_cells",
)


def upgrade() -> None:
    dialect = op.get_context().dialect
    if dialect.name not in ("mssql", "oracle"):
        return

    for table in _TABLES:
        name = f"ux_{table}_active"
        if dialect.name == "mssql":
            op.create_index(
                name, table, ["code"], unique=True, mssql_where=sa.text("is_active = 1"),
            )
        else:
            true_literal = str(sa.true().compile(dialect=dialect))
            op.create_index(
                name,
                table,
                [sa.text(f"CASE WHEN is_active = {true_literal} THEN code END")],
                unique=True,
            )
        op.drop_index(f"ix_{table}_code", table_name=table)


def downgrade() -> None:
    context = op.get_context()
    if context.dialect.name not in ("mssql", "oracle"):
        return

    if context.as_sql:
        raise RuntimeError("Downgrade requires a live connection to check for duplicate codes")
    connection = op.get_bind()
    for table in _TABLES:
        codes = sa.table(table, sa.column("code"))
        duplicates = (
            sa.select(codes.c.code)
            .group_by(codes.c.code)
            .having(sa.func.count() > 1)
            .limit(1)
        )
        if connection.execute(duplicates).first() is not None:
            raise RuntimeError(f"Cannot downgrade: duplicate codes exist in {table}")

    for table in _TABLES:
        op.create_index(f"ix_{table}_code", table, ["code"], unique=True)
        op.drop_index(f"ux_{table}_active", table_name=table)
