"""Add reusable sampling plans and material assignments."""

from alembic import op
import sqlalchemy as sa

revision = "20261201_0002"
down_revision = "20261201_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sampling_plans",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(), nullable=True),
        sa.Column("updated_at_utc", sa.DateTime(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("characteristic", sa.String(255), nullable=False),
        sa.Column("severity", sa.String(50), nullable=True),
        sa.Column("plugin_id", sa.String(255), nullable=False),
        sa.Column("parameters", sa.JSON(), nullable=False),
    )
    op.create_index("ix_sampling_plans_id", "sampling_plans", ["id"])
    op.create_index("ix_sampling_plans_plugin_id", "sampling_plans", ["plugin_id"])
    op.create_table(
        "sampling_plan_materials",
        sa.Column("sampling_plan_id", sa.Uuid(), sa.ForeignKey("sampling_plans.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("material_id", sa.Uuid(), sa.ForeignKey("material_definitions.id", ondelete="CASCADE"), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("sampling_plan_materials")
    op.drop_index("ix_sampling_plans_plugin_id", table_name="sampling_plans")
    op.drop_index("ix_sampling_plans_id", table_name="sampling_plans")
    op.drop_table("sampling_plans")
