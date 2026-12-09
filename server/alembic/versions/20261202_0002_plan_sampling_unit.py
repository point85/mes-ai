"""Store sampling unit size on each sampling plan."""

from alembic import op
import sqlalchemy as sa

revision = "20261202_0002"
down_revision = "20261202_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sampling_plans", sa.Column("sampling_unit_size", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("sampling_plans", "sampling_unit_size")
