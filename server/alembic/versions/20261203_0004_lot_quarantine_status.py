"""Preserve an inventory lot's status while it is quarantined."""

from alembic import op
import sqlalchemy as sa

revision = "20261203_0004"
down_revision = "20261203_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("material_lots", sa.Column("quarantine_previous_status", sa.String(20), nullable=True))


def downgrade() -> None:
    count = op.get_bind().execute(sa.text(
        "SELECT COUNT(*) FROM material_lots WHERE status = 'quarantine'",
    )).scalar_one()
    if count:
        raise RuntimeError("Release quarantined lots before downgrading this migration")
    op.drop_column("material_lots", "quarantine_previous_status")
