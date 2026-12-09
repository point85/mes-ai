"""
MAT-MGMT: SQLAlchemy models for material management.

Entities:
- MaterialDefinition: A raw, intermediate, or finished material (item master)
- Supplier:           A supplier master record, optionally sourced from an ERP
- MaterialLot:        A specific lot/batch of a material with inventory quantity
- MaterialConsumption: A record of material consumed by a WIP unit/lot at a step
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    Column, Date, DateTime, Float, ForeignKey, Index, Integer, String, Table, Text, Uuid,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from mes.framework.db import BaseModel
from mes.core.physical_model.models import EquipmentMaterial  # noqa: F401 — needed for relationship
from mes.core.uom.models import UnitOfMeasure  # noqa: F401 — needed for relationship


TRACKING_LOT = "lot"
TRACKING_UNIT = "unit"
TRACKING_VALUES = (TRACKING_LOT, TRACKING_UNIT)

material_suppliers = Table(
    "material_suppliers",
    BaseModel.metadata,
    Column(
        "material_id",
        Uuid,
        ForeignKey("material_definitions.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "supplier_id",
        Uuid,
        ForeignKey("suppliers.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class MaterialDefinition(BaseModel):
    """
    A material that the factory uses, produces, or stores.

    material_type values:
        raw          — purchased raw material from suppliers
        intermediate — produced in-house and consumed downstream
        finished     — final product shipped to customers
        semi         — semi-finished (SAP HALB)
        consumable   — operating supplies (SAP HIBE)
        packaging    — packaging materials (SAP VERP)
        spare        — spare parts (SAP ERSA)
    """

    __tablename__ = "material_definitions"

    name: Mapped[str] = mapped_column(
        String(255), nullable=False, index=True,
    )
    code: Mapped[str] = mapped_column(
        String(50), unique=True, nullable=False, index=True,
        comment="Unique material code (SKU / part number)",
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    material_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="raw",
        comment="Material type: raw, intermediate, finished, semi, consumable, packaging, spare",
    )
    uom_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("units_of_measure.id"),
        nullable=False,
        comment="Default unit of measure — FK to units_of_measure.id",
    )
    revision: Mapped[str | None] = mapped_column(
        String(20), nullable=True, default=None,
        comment="Material revision level (e.g. Oracle RevisionCode). Null if ERP has no revisions.",
    )
    shelf_life_days: Mapped[int | None] = mapped_column(
        Integer, nullable=True,
        comment="Shelf life in days from receipt. Null means no expiry.",
    )
    sampling_unit_size: Mapped[float | None] = mapped_column(
        Float, nullable=True,
        comment="Quantity in the material UoM represented by one sampling unit",
    )
    tracking: Mapped[str] = mapped_column(
        String(10), nullable=False, default="lot", server_default="lot",
        comment="Inventory tracking: 'lot' (quantity per lot) or 'unit' (one serial-numbered unit, qty 1)",
    )
    preferred_supplier_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("suppliers.id"), nullable=True, index=True,
        comment="Preferred supplier for this material",
    )

    # ── Relationships ───────────────────────────────────────────────
    uom_rel: Mapped["UnitOfMeasure"] = relationship(
        "UnitOfMeasure",
        foreign_keys=[uom_id],
        lazy="selectin",
    )

    @property
    def uom_symbol(self) -> str | None:
        return self.uom_rel.symbol if self.uom_rel else None

    @property
    def tracking_method(self) -> str:
        """'unit' (serial-number tracked, qty always 1) or 'lot', from the tracking attribute."""
        return self.tracking or "lot"

    lots: Mapped[list["MaterialLot"]] = relationship(
        "MaterialLot", back_populates="material", cascade="all, delete-orphan",
    )
    suppliers: Mapped[list["Supplier"]] = relationship(
        "Supplier", secondary=material_suppliers, back_populates="materials",
        lazy="selectin",
    )
    preferred_supplier_rel: Mapped["Supplier | None"] = relationship(
        "Supplier", foreign_keys=[preferred_supplier_id], lazy="selectin",
    )
    equipment_setups: Mapped[list["EquipmentMaterial"]] = relationship(
        "EquipmentMaterial", back_populates="material",
    )

    @property
    def supplier_ids(self) -> list[uuid.UUID]:
        return [supplier.id for supplier in self.suppliers]

    def __repr__(self) -> str:
        return (
            f"<MaterialDefinition id={self.id} code={self.code} "
            f"type={self.material_type}>"
        )


class Supplier(BaseModel):
    """A supplier that provides material to the factory."""

    __tablename__ = "suppliers"
    __table_args__ = (
        UniqueConstraint(
            "source_system", "external_id",
            name="uq_suppliers_source_external_id",
        ),
    )

    name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_system: Mapped[str] = mapped_column(
        String(50), nullable=False, default="local", server_default="local",
        comment="Source system used to scope the supplier identifier (local, oracle, sap, etc.)",
    )
    external_id: Mapped[str] = mapped_column(
        String(255), nullable=False, default=lambda: str(uuid.uuid4()),
        comment="Supplier identifier from its source system",
    )

    lots: Mapped[list["MaterialLot"]] = relationship(
        "MaterialLot", back_populates="supplier_rel",
    )
    materials: Mapped[list["MaterialDefinition"]] = relationship(
        "MaterialDefinition", secondary=material_suppliers,
        back_populates="suppliers", lazy="selectin",
    )

    def __repr__(self) -> str:
        return f"<Supplier id={self.id} name={self.name}>"


class MaterialLotQualityEvent(BaseModel):
    """Audit record for an inventory lot's quality status transition."""

    __tablename__ = "material_lot_quality_events"
    __table_args__ = (
        Index("ix_material_lot_quality_events_lot_created", "lot_id", "created_at", "id"),
    )

    lot_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("material_lots.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    actor: Mapped[str] = mapped_column(String(255), nullable=False)
    comment: Mapped[str] = mapped_column(Text, nullable=False)
    inspection_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("sampling_inspections.id"), nullable=True,
    )


class MaterialLot(BaseModel):
    """
    A specific lot/batch of a material with tracked inventory.

    Status lifecycle:
        available — lot is in stock and available for consumption
        reserved  — lot is earmarked for a specific order (not yet consumed)
        consumed  — entire lot quantity has been consumed
        expired   — lot has passed its expiry date and is no longer usable
    """

    __tablename__ = "material_lots"

    material_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("material_definitions.id"),
        nullable=False, index=True,
    )
    lot_number: Mapped[str] = mapped_column(
        String(200), unique=True, nullable=False, index=True,
        comment="Unique lot identifier (supplier lot number or internal batch ID)",
    )
    quantity_on_hand: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0,
        comment="Current quantity available",
    )
    quantity_reserved: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0,
        comment="Quantity reserved for specific orders but not yet consumed",
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="available",
        comment="Lot status: available, reserved, consumed, expired, finished, shipped, quarantine",
    )
    quarantine_previous_status: Mapped[str | None] = mapped_column(
        String(20), nullable=True,
    )
    received_date: Mapped[date | None] = mapped_column(
        Date, nullable=True,
        comment="Date the lot was received into inventory",
    )
    expiry_date: Mapped[date | None] = mapped_column(
        Date, nullable=True,
        comment="Expiry date (auto-calculated from shelf_life_days if set)",
    )
    supplier: Mapped[str | None] = mapped_column(
        String(255), nullable=True,
        comment="Supplier name retained for compatibility with existing clients",
    )
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("suppliers.id"), nullable=True, index=True,
        comment="Supplier associated with this received material lot",
    )

    # ── Relationships ───────────────────────────────────────────────
    material: Mapped["MaterialDefinition"] = relationship(
        "MaterialDefinition", back_populates="lots", lazy="selectin",
    )
    supplier_rel: Mapped["Supplier | None"] = relationship(
        "Supplier", back_populates="lots", lazy="selectin",
    )

    @property
    def supplier_info(self) -> "Supplier | None":
        return self.supplier_rel

    tracking_override: Mapped[str | None] = mapped_column(
        String(10), nullable=True, default=None,
        comment="Tracking method fixed when the lot was created from WIP (unit or lot); null uses the material default",
    )

    @property
    def tracking_method(self) -> str:
        return self.tracking_override or self.material.tracking_method

    @property
    def is_unit_tracked(self) -> bool:
        return self.tracking_method == "unit"

    consumptions: Mapped[list["MaterialConsumption"]] = relationship(
        "MaterialConsumption", back_populates="material_lot",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return (
            f"<MaterialLot id={self.id} lot_number={self.lot_number} "
            f"on_hand={self.quantity_on_hand} status={self.status}>"
        )


class MaterialConsumption(BaseModel):
    """
    A record of material consumed by a WIP unit or lot at a specific route step.
    Links the material lot to the WIP being produced, enabling genealogy/traceability.
    """

    __tablename__ = "material_consumptions"

    material_lot_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("material_lots.id"),
        nullable=False, index=True,
    )
    unit_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("units.id"),
        nullable=True, index=True,
        comment="WIP unit that consumed this material (null if lot-based)",
    )
    lot_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("lots.id"),
        nullable=True, index=True,
        comment="WIP lot that consumed this material (null if unit-based)",
    )
    step_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("process_segments.id"),
        nullable=True, index=True,
        comment="Route step at which consumption occurred",
    )
    quantity_consumed: Mapped[float] = mapped_column(
        Float, nullable=False,
        comment="Quantity of material consumed",
    )
    consumed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        comment="Timestamp when consumption was recorded",
    )
    consumed_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False), nullable=True,
        comment="Timestamp when consumption was recorded (UTC)",
    )

    # ── Relationships ───────────────────────────────────────────────
    material_lot: Mapped["MaterialLot"] = relationship(
        "MaterialLot", back_populates="consumptions",
    )

    def __repr__(self) -> str:
        return (
            f"<MaterialConsumption id={self.id} "
            f"lot={self.material_lot_id} qty={self.quantity_consumed}>"
        )
