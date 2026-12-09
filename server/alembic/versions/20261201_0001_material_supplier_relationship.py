"""add material-supplier many-to-many and preferred supplier

Revision ID: 20261201_0001
Revises: 20261104_0001
Create Date: 2026-12-01
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261201_0001"
down_revision = "20261104_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "material_suppliers",
        sa.Column("material_id", sa.Uuid(), nullable=False),
        sa.Column("supplier_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["material_id"],
            ["material_definitions.id"],
            name="fk_material_suppliers_material_id_material_definitions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["suppliers.id"],
            name="fk_material_suppliers_supplier_id_suppliers",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "material_id", "supplier_id",
            name="pk_material_suppliers",
        ),
    )
    op.create_index(
        "ix_material_suppliers_supplier_id",
        "material_suppliers",
        ["supplier_id"],
    )

    with op.batch_alter_table("material_definitions") as batch_op:
        batch_op.add_column(
            sa.Column("preferred_supplier_id", sa.Uuid(), nullable=True),
        )
        batch_op.create_foreign_key(
            "fk_material_definitions_preferred_supplier_id_suppliers",
            "suppliers",
            ["preferred_supplier_id"],
            ["id"],
        )
        batch_op.create_index(
            "ix_material_definitions_preferred_supplier_id",
            ["preferred_supplier_id"],
        )


def downgrade() -> None:
    with op.batch_alter_table("material_definitions") as batch_op:
        batch_op.drop_index("ix_material_definitions_preferred_supplier_id")
        batch_op.drop_constraint(
            "fk_material_definitions_preferred_supplier_id_suppliers",
            type_="foreignkey",
        )
        batch_op.drop_column("preferred_supplier_id")

    op.drop_index(
        "ix_material_suppliers_supplier_id",
        table_name="material_suppliers",
    )
    op.drop_table("material_suppliers")
