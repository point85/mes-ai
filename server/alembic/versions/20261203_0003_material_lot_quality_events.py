"""Store inventory lot quality transition audit history."""

from alembic import op
import sqlalchemy as sa

revision = "20261203_0003"
down_revision = "20261203_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "material_lot_quality_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(), nullable=True),
        sa.Column("updated_at_utc", sa.DateTime(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), sa.ForeignKey("material_lots.id"), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("comment", sa.Text(), nullable=False),
        sa.Column("inspection_id", sa.Uuid(), sa.ForeignKey("sampling_inspections.id"), nullable=True),
    )
    op.create_index("ix_material_lot_quality_events_id", "material_lot_quality_events", ["id"])
    op.create_index(
        "ix_material_lot_quality_events_lot_created",
        "material_lot_quality_events", ["lot_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_material_lot_quality_events_lot_created", table_name="material_lot_quality_events")
    op.drop_index("ix_material_lot_quality_events_id", table_name="material_lot_quality_events")
    op.drop_table("material_lot_quality_events")
