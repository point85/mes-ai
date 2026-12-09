"""add suppliers and link them to material lots

Revision ID: 20261104_0001
Revises: 20261103_0001
Create Date: 2026-11-04
"""
from __future__ import annotations

from datetime import datetime, timezone
import uuid

from alembic import op
import sqlalchemy as sa

revision = "20261104_0001"
down_revision = "20261103_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "suppliers",
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source_system", sa.String(length=50), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(), nullable=True),
        sa.Column("updated_at_utc", sa.DateTime(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_system", "external_id",
            name="uq_suppliers_source_external_id",
        ),
    )
    op.create_index("ix_suppliers_id", "suppliers", ["id"], unique=False)
    op.create_index("ix_suppliers_name", "suppliers", ["name"], unique=False)

    with op.batch_alter_table("material_lots") as batch_op:
        batch_op.add_column(sa.Column("supplier_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            "fk_material_lots_supplier_id_suppliers",
            "suppliers",
            ["supplier_id"],
            ["id"],
        )
        batch_op.create_index("ix_material_lots_supplier_id", ["supplier_id"])

    bind = op.get_bind()
    material_lots = sa.table(
        "material_lots",
        sa.column("id", sa.Uuid()),
        sa.column("supplier", sa.String(length=255)),
        sa.column("supplier_id", sa.Uuid()),
    )
    suppliers = sa.table(
        "suppliers",
        sa.column("id", sa.Uuid()),
        sa.column("name", sa.String(length=255)),
        sa.column("description", sa.Text()),
        sa.column("source_system", sa.String(length=50)),
        sa.column("external_id", sa.String(length=255)),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
        sa.column("created_at_utc", sa.DateTime()),
        sa.column("updated_at_utc", sa.DateTime()),
        sa.column("is_active", sa.Boolean()),
    )
    now = datetime.now(timezone.utc)
    names = list(bind.execute(
        sa.select(material_lots.c.supplier)
        .where(material_lots.c.supplier.is_not(None), material_lots.c.supplier != "")
        .distinct()
    ).scalars())
    for name in names:
        supplier_id = uuid.uuid4()
        bind.execute(
            sa.insert(suppliers).values(
                id=supplier_id,
                name=name,
                description=None,
                source_system="local",
                external_id=str(uuid.uuid4()),
                created_at=now,
                updated_at=now,
                created_at_utc=now.replace(tzinfo=None),
                updated_at_utc=now.replace(tzinfo=None),
                is_active=True,
            )
        )
        bind.execute(
            sa.update(material_lots)
            .where(material_lots.c.supplier == name)
            .values(supplier_id=supplier_id)
        )


def downgrade() -> None:
    with op.batch_alter_table("material_lots") as batch_op:
        batch_op.drop_index("ix_material_lots_supplier_id")
        batch_op.drop_constraint("fk_material_lots_supplier_id_suppliers", type_="foreignkey")
        batch_op.drop_column("supplier_id")

    op.drop_index("ix_suppliers_name", table_name="suppliers")
    op.drop_index("ix_suppliers_id", table_name="suppliers")
    op.drop_table("suppliers")
