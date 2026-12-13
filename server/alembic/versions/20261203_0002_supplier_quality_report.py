"""Attribute inspection history and receipt status to suppliers."""

from alembic import op
import sqlalchemy as sa

revision = "20261203_0002"
down_revision = "20261203_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("inventory_transactions", sa.Column("receipt_supplier_id", sa.Uuid(), nullable=True))
    op.add_column("sampling_inspections", sa.Column("supplier_id", sa.Uuid(), nullable=True))
    op.add_column(
        "sampling_inspections",
        sa.Column("lot_received", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_sampling_inspections_supplier_id", "sampling_inspections", ["supplier_id"])
    op.execute(sa.text("""
        UPDATE inventory_transactions SET receipt_supplier_id =
            (SELECT supplier_id FROM material_lots WHERE material_lots.id = inventory_transactions.material_lot_id)
        WHERE transaction_type = 'receive'
    """))
    op.execute(sa.text("""
        UPDATE sampling_inspections SET supplier_id =
            (SELECT supplier_id FROM material_lots WHERE material_lots.id = sampling_inspections.lot_id)
    """))
    dialect = op.get_context().dialect
    true_literal = str(sa.true().compile(dialect=dialect))
    false_literal = str(sa.false().compile(dialect=dialect))
    op.execute(sa.text(f"""
        UPDATE sampling_inspections SET lot_received = CASE WHEN EXISTS (
            SELECT 1 FROM inventory_transactions
            WHERE inventory_transactions.material_lot_id = sampling_inspections.lot_id
              AND inventory_transactions.transaction_type = 'receive'
              AND inventory_transactions.receipt_supplier_id = sampling_inspections.supplier_id
        ) THEN {true_literal} ELSE {false_literal} END
    """))


def downgrade() -> None:
    op.drop_index("ix_sampling_inspections_supplier_id", table_name="sampling_inspections")
    op.drop_column("sampling_inspections", "lot_received")
    op.drop_column("sampling_inspections", "supplier_id")
    op.drop_column("inventory_transactions", "receipt_supplier_id")
