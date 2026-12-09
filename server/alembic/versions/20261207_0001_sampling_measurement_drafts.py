"""Persist partial measurements for inspection cycles."""

from alembic import op
import sqlalchemy as sa

revision = "20261207_0001"
down_revision = "20261203_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sampling_cycles", sa.Column("measurement_drafts", sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    count = op.get_bind().execute(
        sa.text("SELECT COUNT(*) FROM sampling_cycles WHERE measurement_drafts IS NOT NULL"),
    ).scalar_one()
    if count:
        raise RuntimeError("Cannot downgrade while saved measurement drafts exist")
    op.drop_column("sampling_cycles", "measurement_drafts")
