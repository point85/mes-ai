"""Persist inspection cycles and their plan results."""

from alembic import op
import sqlalchemy as sa

revision = "20261203_0005"
down_revision = "20261203_0004"
branch_labels = None
depends_on = None


def _common_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(), nullable=True),
        sa.Column("updated_at_utc", sa.DateTime(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "sampling_cycles", *_common_columns(),
        sa.Column("lot_id", sa.Uuid(), sa.ForeignKey("material_lots.id"), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("plans", sa.JSON(), nullable=False),
        sa.Column("purpose", sa.String(20), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("started_by", sa.String(255), nullable=False),
    )
    op.create_index("ix_sampling_cycles_id", "sampling_cycles", ["id"])
    op.create_index("ix_sampling_cycles_lot_current", "sampling_cycles", ["lot_id", "is_current"])
    op.create_table(
        "sampling_cycle_results", *_common_columns(),
        sa.Column("cycle_id", sa.Uuid(), sa.ForeignKey("sampling_cycles.id"), nullable=False),
        sa.Column("plan_id", sa.Uuid(), sa.ForeignKey("sampling_plans.id"), nullable=False),
        sa.Column("inspection_id", sa.Uuid(), sa.ForeignKey("sampling_inspections.id"), nullable=False, unique=True),
        sa.UniqueConstraint("cycle_id", "plan_id", name="uq_sampling_cycle_result_plan"),
    )
    op.create_index("ix_sampling_cycle_results_id", "sampling_cycle_results", ["id"])
    op.create_index("ix_sampling_cycle_results_cycle_id", "sampling_cycle_results", ["cycle_id"])


def downgrade() -> None:
    count = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM sampling_cycles")).scalar_one()
    if count:
        raise RuntimeError("Cannot downgrade while inspection cycle history exists")
    op.drop_index("ix_sampling_cycle_results_cycle_id", table_name="sampling_cycle_results")
    op.drop_index("ix_sampling_cycle_results_id", table_name="sampling_cycle_results")
    op.drop_table("sampling_cycle_results")
    op.drop_index("ix_sampling_cycles_lot_current", table_name="sampling_cycles")
    op.drop_index("ix_sampling_cycles_id", table_name="sampling_cycles")
    op.drop_table("sampling_cycles")
