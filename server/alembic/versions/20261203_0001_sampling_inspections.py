"""Persist sampling inspection history."""

from alembic import op
import sqlalchemy as sa

revision = "20261203_0001"
down_revision = "20261202_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sampling_inspections",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(), nullable=True),
        sa.Column("updated_at_utc", sa.DateTime(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), sa.ForeignKey("material_lots.id"), nullable=False),
        sa.Column("plan_id", sa.Uuid(), sa.ForeignKey("sampling_plans.id"), nullable=False),
        sa.Column("lot_number", sa.String(200), nullable=False),
        sa.Column("supplier_name", sa.String(255), nullable=True),
        sa.Column("material_name", sa.String(255), nullable=False),
        sa.Column("plan_name", sa.String(255), nullable=False),
        sa.Column("characteristic", sa.String(255), nullable=False),
        sa.Column("severity", sa.String(50), nullable=True),
        sa.Column("inspector", sa.String(255), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("plan_parameters", sa.JSON(), nullable=False),
        sa.Column("design", sa.JSON(), nullable=False),
        sa.Column("inputs", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
    )
    op.create_index("ix_sampling_inspections_id", "sampling_inspections", ["id"])
    op.create_index("ix_sampling_inspections_lot_id", "sampling_inspections", ["lot_id"])
    op.create_index("ix_sampling_inspections_created_at", "sampling_inspections", ["created_at", "id"])


def downgrade() -> None:
    op.drop_index("ix_sampling_inspections_created_at", table_name="sampling_inspections")
    op.drop_index("ix_sampling_inspections_lot_id", table_name="sampling_inspections")
    op.drop_index("ix_sampling_inspections_id", table_name="sampling_inspections")
    op.drop_table("sampling_inspections")
