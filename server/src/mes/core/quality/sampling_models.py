"""Reusable sampling-plan instances and their material assignments."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import Boolean, Column, Float, ForeignKey, Index, JSON, String, Table, Text, UniqueConstraint, Uuid, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from mes.framework.db.base import Base, BaseModel

if TYPE_CHECKING:
    from mes.core.material.models import MaterialDefinition

sampling_plan_materials = Table(
    "sampling_plan_materials",
    Base.metadata,
    Column[UUID]("sampling_plan_id", Uuid, ForeignKey("sampling_plans.id", ondelete="CASCADE"), primary_key=True),
    Column[UUID]("material_id", Uuid, ForeignKey("material_definitions.id", ondelete="CASCADE"), primary_key=True),
)


class SamplingPlan(BaseModel):
    __tablename__ = "sampling_plans"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    characteristic: Mapped[str] = mapped_column(String(255), nullable=False)
    severity: Mapped[str | None] = mapped_column(String(50), nullable=True)
    plugin_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    sampling_unit_size: Mapped[float | None] = mapped_column(Float, nullable=True)
    limit_direction: Mapped[str | None] = mapped_column(String(10), nullable=True)
    specification_limit: Mapped[float | None] = mapped_column(Float, nullable=True)

    materials: Mapped[list["MaterialDefinition"]] = relationship(
        "MaterialDefinition", secondary=sampling_plan_materials, lazy="selectin",
    )


class SamplingInspection(BaseModel):
    __tablename__ = "sampling_inspections"
    __table_args__ = (Index("ix_sampling_inspections_created_at", "created_at", "id"),)

    lot_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("material_lots.id"), nullable=False, index=True)
    plan_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("sampling_plans.id"), nullable=False)
    supplier_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    lot_received: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    lot_number: Mapped[str] = mapped_column(String(200), nullable=False)
    supplier_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    material_name: Mapped[str] = mapped_column(String(255), nullable=False)
    plan_name: Mapped[str] = mapped_column(String(255), nullable=False)
    characteristic: Mapped[str] = mapped_column(String(255), nullable=False)
    severity: Mapped[str | None] = mapped_column(String(50), nullable=True)
    inspector: Mapped[str] = mapped_column(String(255), nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    plan_parameters: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    design: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class SamplingCycle(BaseModel):
    __tablename__ = "sampling_cycles"
    __table_args__ = (Index("ix_sampling_cycles_lot_current", "lot_id", "is_current"),)

    lot_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("material_lots.id"), nullable=False)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    plans: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    measurement_drafts: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    purpose: Mapped[str] = mapped_column(String(20), nullable=False)
    state: Mapped[str] = mapped_column(String(20), nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    started_by: Mapped[str] = mapped_column(String(255), nullable=False)


class SamplingCycleResult(BaseModel):
    __tablename__ = "sampling_cycle_results"
    __table_args__ = (UniqueConstraint("cycle_id", "plan_id", name="uq_sampling_cycle_result_plan"),)

    cycle_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("sampling_cycles.id"), nullable=False, index=True)
    plan_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("sampling_plans.id"), nullable=False)
    inspection_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("sampling_inspections.id"), nullable=False, unique=True)
