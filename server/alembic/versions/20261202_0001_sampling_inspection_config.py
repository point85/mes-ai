"""Add sampling unit and variable inspection limit configuration."""

from alembic import op
import sqlalchemy as sa

revision = "20261202_0001"
down_revision = "20261201_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("material_definitions", sa.Column("sampling_unit_size", sa.Float(), nullable=True))
    op.add_column("sampling_plans", sa.Column("limit_direction", sa.String(10), nullable=True))
    op.add_column("sampling_plans", sa.Column("specification_limit", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("sampling_plans", "specification_limit")
    op.drop_column("sampling_plans", "limit_direction")
    op.drop_column("material_definitions", "sampling_unit_size")
