"""
MAT-MGMT: Business logic service for material management.

Provides CRUD for material definitions and lots, material consumption
recording, and inventory-quantity management.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Literal, Sequence
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy import true as sql_true

from mes.framework.api.exceptions import ConflictException, NotFoundException, ValidationException
from mes.framework.api.pagination import PaginationParams, paginate_query
from mes.framework.events import event_bus

from .events import material_consumed, material_lot_created
from .exceptions import (
    DuplicateLotNumberException,
    DuplicateMaterialCodeException,
    InsufficientQuantityException,
    MaterialLotNotAvailableException,
    UnitTrackedRestrictionException,
)
from .models import MaterialConsumption, MaterialDefinition, MaterialLot, MaterialLotQualityEvent, Supplier

logger = logging.getLogger("mes.material")


def record_lot_quality_event(
    session: AsyncSession,
    *,
    lot_id: UUID,
    action: Literal["quarantine", "release"],
    source: Literal["operator", "automatic"],
    actor: str,
    comment: str | None = None,
    inspection_id: UUID | None = None,
    plan_name: str | None = None,
) -> MaterialLotQualityEvent:
    """Add an audit event to the transaction that changes the lot status."""
    if action not in ("quarantine", "release") or source not in ("operator", "automatic"):
        raise ValidationException(message="Invalid quality audit action or source")
    if not actor.strip():
        raise ValidationException(message="A quality audit actor is required")
    if source == "operator":
        if comment is None or not comment.strip():
            raise ValidationException(message="A comment is required for an operator quality action")
        event_comment = comment.strip()
    elif action == "quarantine":
        if not plan_name or not plan_name.strip() or inspection_id is None:
            raise ValidationException(message="An inspection and plan name are required for automatic quarantine")
        event_comment = f"Quarantined due to failure of IQA test {plan_name}"
    else:
        event_comment = "Released due to all IQA tests having been passed."
    event = MaterialLotQualityEvent(
        lot_id=lot_id,
        action=action,
        source=source,
        actor=actor,
        comment=event_comment,
        inspection_id=inspection_id,
    )
    session.add(event)
    return event


class MaterialService:
    """Service class for material-definition CRUD."""

    # ─── Queries ─────────────────────────────────────────────────────

    @staticmethod
    async def list_materials(
        session: AsyncSession,
        params: PaginationParams,
        material_type: str | None = None,
    ) -> tuple[Sequence[MaterialDefinition], str | None, bool]:
        """List active material definitions with optional type filter."""
        stmt = (
            select(MaterialDefinition)
            .options(
                selectinload(MaterialDefinition.uom_rel),
                selectinload(MaterialDefinition.suppliers),
                selectinload(MaterialDefinition.preferred_supplier_rel),
            )
            .where(MaterialDefinition.is_active == sql_true())
        )
        if material_type is not None:
            stmt = stmt.where(MaterialDefinition.material_type == material_type)
        return await paginate_query(session, stmt, MaterialDefinition, params)

    @staticmethod
    async def get_material(
        session: AsyncSession, material_id: UUID,
    ) -> MaterialDefinition:
        """Get a material definition by ID. Raises NotFoundException if missing."""
        stmt = (
            select(MaterialDefinition)
            .options(
                selectinload(MaterialDefinition.uom_rel),
                selectinload(MaterialDefinition.suppliers),
                selectinload(MaterialDefinition.preferred_supplier_rel),
            )
            .where(
                MaterialDefinition.id == material_id,
                MaterialDefinition.is_active == sql_true(),
            )
        )
        result = await session.execute(stmt)
        material = result.scalar_one_or_none()
        if material is None:
            raise NotFoundException(
                resource="MaterialDefinition", resource_id=str(material_id),
            )
        return material

    # ─── Mutations ───────────────────────────────────────────────────

    @staticmethod
    async def create_material(
        session: AsyncSession, **kwargs: Any,
    ) -> MaterialDefinition:
        """Create a new material definition. Raises DuplicateMaterialCodeException if code exists."""
        existing = await session.execute(
            select(MaterialDefinition).where(
                MaterialDefinition.code == kwargs["code"],
            )
        )
        if existing.scalar_one_or_none() is not None:
            raise DuplicateMaterialCodeException(kwargs["code"])

        supplier_ids = kwargs.pop("supplier_ids", [])
        preferred_supplier_id = kwargs.pop("preferred_supplier_id", None)
        suppliers = await MaterialService._get_suppliers(session, supplier_ids)
        preferred_supplier = None
        if preferred_supplier_id is not None:
            preferred_supplier = await SupplierService.get_supplier(
                session, preferred_supplier_id,
            )
            if preferred_supplier not in suppliers:
                suppliers.append(preferred_supplier)

        material = MaterialDefinition(**kwargs)
        material.suppliers = suppliers
        material.preferred_supplier_rel = preferred_supplier
        session.add(material)
        await session.flush()
        await session.refresh(
            material,
            attribute_names=[
                "uom_rel", "suppliers", "preferred_supplier_rel",
            ],
        )

        logger.info(
            "Created material definition %s (%s)",
            material.id, material.code,
        )
        return material

    @staticmethod
    async def update_material(
        session: AsyncSession, material_id: UUID, **kwargs: Any,
    ) -> MaterialDefinition:
        """Update a material definition. Only non-None values are applied."""
        material = await MaterialService.get_material(session, material_id)

        new_uom_id = kwargs.get("uom_id")
        if new_uom_id is not None and new_uom_id != material.uom_id:
            from mes.core.quality.sampling_models import SamplingPlan, sampling_plan_materials

            assigned_plan_ids = select(sampling_plan_materials.c.sampling_plan_id).where(
                sampling_plan_materials.c.material_id == material_id,
            )
            conflicting_plan = (await session.execute(
                select(SamplingPlan.name)
                .join(sampling_plan_materials, sampling_plan_materials.c.sampling_plan_id == SamplingPlan.id)
                .join(MaterialDefinition, MaterialDefinition.id == sampling_plan_materials.c.material_id)
                .where(
                    SamplingPlan.id.in_(assigned_plan_ids),
                    SamplingPlan.is_active == sql_true(),
                    MaterialDefinition.id != material_id,
                    MaterialDefinition.is_active == sql_true(),
                    MaterialDefinition.uom_id != new_uom_id,
                )
                .limit(1)
            )).scalar_one_or_none()
            if conflicting_plan is not None:
                raise ValidationException(
                    message=f"Materials assigned to sampling plan '{conflicting_plan}' must use the same unit of measure",
                )

        # Check code uniqueness if changing
        new_code = kwargs.get("code")
        if new_code is not None and new_code != material.code:
            existing = await session.execute(
                select(MaterialDefinition).where(
                    MaterialDefinition.code == new_code,
                    MaterialDefinition.id != material_id,
                )
            )
            if existing.scalar_one_or_none() is not None:
                raise DuplicateMaterialCodeException(new_code)

        supplier_ids = kwargs.pop("supplier_ids", None)
        if supplier_ids is not None:
            material.suppliers = await MaterialService._get_suppliers(
                session, supplier_ids,
            )

        if "preferred_supplier_id" in kwargs:
            preferred_supplier_id = kwargs.pop("preferred_supplier_id")
            if preferred_supplier_id is None:
                material.preferred_supplier_rel = None
            else:
                preferred_supplier = await SupplierService.get_supplier(
                    session, preferred_supplier_id,
                )
                if preferred_supplier not in material.suppliers:
                    material.suppliers.append(preferred_supplier)
                material.preferred_supplier_rel = preferred_supplier
        elif supplier_ids is not None and (
            material.preferred_supplier_rel is not None
            and material.preferred_supplier_rel not in material.suppliers
        ):
            material.preferred_supplier_rel = None

        for key, value in kwargs.items():
            if value is not None or key == "sampling_unit_size":
                setattr(material, key, value)
        await session.flush()
        await session.refresh(
            material,
            attribute_names=[
                "uom_rel", "suppliers", "preferred_supplier_rel",
            ],
        )

        logger.info(
            "Updated material definition %s (%s)", material.id, material.code,
        )
        return material

    @staticmethod
    async def _get_suppliers(
        session: AsyncSession, supplier_ids: Sequence[UUID],
    ) -> list[Supplier]:
        unique_ids = list(dict.fromkeys(supplier_ids))
        if not unique_ids:
            return []

        result = await session.execute(
            select(Supplier).where(
                Supplier.id.in_(unique_ids),
                Supplier.is_active == sql_true(),
            )
        )
        suppliers_by_id = {supplier.id: supplier for supplier in result.scalars()}
        for supplier_id in unique_ids:
            if supplier_id not in suppliers_by_id:
                raise NotFoundException(
                    resource="Supplier", resource_id=str(supplier_id),
                )
        return [suppliers_by_id[supplier_id] for supplier_id in unique_ids]

    @staticmethod
    async def delete_material(
        session: AsyncSession, material_id: UUID,
    ) -> None:
        """Soft-delete a material definition."""
        material = await MaterialService.get_material(session, material_id)
        material.is_active = False
        await session.flush()
        logger.info(
            "Soft-deleted material definition %s (%s)", material.id, material.code,
        )


class MaterialLotService:
    """Service class for material-lot CRUD and consumption."""

    # ─── Queries ─────────────────────────────────────────────────────

    @staticmethod
    async def list_lots(
        session: AsyncSession,
        params: PaginationParams,
        material_id: UUID | None = None,
        material_code: str | None = None,
        status: str | None = None,
        lot_number: str | None = None,
    ) -> tuple[Sequence[MaterialLot], str | None, bool]:
        """List active material lots with optional filters."""
        stmt = (
            select(MaterialLot)
            .options(selectinload(MaterialLot.supplier_rel))
            .where(MaterialLot.is_active == sql_true())
        )
        if lot_number is not None:
            stmt = stmt.where(MaterialLot.lot_number == lot_number)
        if material_id is not None:
            stmt = stmt.where(MaterialLot.material_id == material_id)
        if material_code is not None:
            stmt = stmt.join(MaterialLot.material).where(
                MaterialDefinition.code == material_code
            )
        if status is not None:
            stmt = stmt.where(MaterialLot.status == status)
        else:
            # Shipped items have left inventory; only an explicit status filter shows them.
            stmt = stmt.where(MaterialLot.status != "shipped")
        return await paginate_query(session, stmt, MaterialLot, params)

    @staticmethod
    async def get_lot(
        session: AsyncSession, lot_id: UUID,
    ) -> MaterialLot:
        """Get a material lot by ID. Raises NotFoundException if missing."""
        stmt = select(MaterialLot).where(
            MaterialLot.id == lot_id,
            MaterialLot.is_active == sql_true(),
        ).options(selectinload(MaterialLot.supplier_rel))
        result = await session.execute(stmt)
        lot = result.scalar_one_or_none()
        if lot is None:
            raise NotFoundException(
                resource="MaterialLot", resource_id=str(lot_id),
            )
        return lot

    @staticmethod
    async def lock_lot(session: AsyncSession, lot_id: UUID) -> MaterialLot:
        statement = select(MaterialLot).where(
            MaterialLot.id == lot_id, MaterialLot.is_active == sql_true(),
        )
        if session.get_bind().dialect.name == "mssql":
            statement = statement.with_hint(MaterialLot, "WITH (UPDLOCK, ROWLOCK)", dialect_name="mssql")
        else:
            statement = statement.with_for_update()
        lot = await session.scalar(statement.execution_options(populate_existing=True))
        if lot is None:
            raise NotFoundException(resource="MaterialLot", resource_id=str(lot_id))
        return lot

    @staticmethod
    async def assert_not_quarantined(session: AsyncSession, lot_id: UUID) -> MaterialLot:
        lot = await MaterialLotService.lock_lot(session, lot_id)
        from mes.core.quality.sampling_cycles import has_quality_hold

        if lot.status == "quarantine" or await has_quality_hold(session, lot):
            raise MaterialLotNotAvailableException(lot.lot_number, "quality hold")
        return lot

    @staticmethod
    async def quarantine(
        session: AsyncSession,
        lot_id: UUID,
        *,
        source: Literal["operator", "automatic"],
        actor: str,
        comment: str | None = None,
        inspection_id: UUID | None = None,
        plan_name: str | None = None,
    ) -> MaterialLot:
        lot = await MaterialLotService.lock_lot(session, lot_id)
        if lot.status == "quarantine":
            return lot
        if lot.status in ("consumed", "shipped"):
            raise ValidationException(message="A consumed or shipped lot cannot be quarantined")
        record_lot_quality_event(
            session, lot_id=lot.id, action="quarantine", source=source, actor=actor,
            comment=comment, inspection_id=inspection_id, plan_name=plan_name,
        )
        lot.quarantine_previous_status = lot.status
        lot.status = "quarantine"
        await session.flush()
        return lot

    @staticmethod
    async def release_quarantine(
        session: AsyncSession, lot_id: UUID, *, actor: str, comment: str | None = None,
        source: Literal["operator", "automatic"] = "operator",
    ) -> MaterialLot:
        lot = await MaterialLotService.lock_lot(session, lot_id)
        from mes.core.quality.sampling_cycles import current_cycle, has_quality_hold, start_cycle

        held = await has_quality_hold(session, lot) if source == "operator" else False
        if lot.status != "quarantine" and not held:
            raise ValidationException(message="The lot is not quarantined or held")
        if lot.status == "quarantine" and lot.quarantine_previous_status not in (
            "available", "reserved", "expired", "finished",
        ):
            raise ValidationException(message="The lot's previous status is missing or invalid")
        record_lot_quality_event(
            session, lot_id=lot.id, action="release", source=source, actor=actor, comment=comment,
        )
        if source == "operator" and held:
            cycle = await current_cycle(session, lot.id)
            if cycle is None:
                cycle = await start_cycle(session, lot, purpose="initial", actor=actor)
            if cycle is None:
                raise ValidationException(message="Unable to override the inspection hold")
            cycle.state = "overridden"
        if lot.status == "quarantine":
            assert lot.quarantine_previous_status is not None
            lot.status = lot.quarantine_previous_status
            lot.quarantine_previous_status = None
        await session.flush()
        return lot

    # ─── Mutations ───────────────────────────────────────────────────

    @staticmethod
    async def create_lot(
        session: AsyncSession, **kwargs: Any,
    ) -> MaterialLot:
        """Create a new material lot. Raises DuplicateLotNumberException if lot_number exists."""
        existing = await session.execute(
            select(MaterialLot).where(
                MaterialLot.lot_number == kwargs["lot_number"],
            )
        )
        if existing.scalar_one_or_none() is not None:
            raise DuplicateLotNumberException(kwargs["lot_number"])

        lot = MaterialLot(**kwargs)
        material = await session.get(MaterialDefinition, lot.material_id)
        if material is None:
            raise NotFoundException(
                resource="MaterialDefinition", resource_id=str(lot.material_id),
            )
        supplier = None
        if lot.supplier_id is not None:
            supplier = await SupplierService.get_supplier(session, lot.supplier_id)
            lot.supplier = supplier.name
        elif lot.supplier:
            supplier = await SupplierService.get_or_create_local_supplier(
                session, lot.supplier,
            )
            lot.supplier_id = supplier.id
            lot.supplier = supplier.name
        session.add(lot)
        # Set relationships after adding the lot to avoid autoflush warnings on backrefs.
        lot.material = material
        if supplier is not None:
            lot.supplier_rel = supplier
        # Unit-tracked (serial number) inventory always has a quantity of one.
        lot.quantity_on_hand = (
            1.0 if lot.tracking_method == "unit" else (lot.quantity_on_hand or 0.0)
        )
        await session.flush()

        await event_bus.publish(
            material_lot_created(
                str(lot.id),
                str(lot.material_id),
                lot.lot_number,
                lot.quantity_on_hand,
            )
        )
        logger.info(
            "Created material lot %s (%s) qty=%s",
            lot.id, lot.lot_number, lot.quantity_on_hand,
        )
        return lot

    @staticmethod
    async def update_lot(
        session: AsyncSession, lot_id: UUID, **kwargs: Any,
    ) -> MaterialLot:
        """Update a material lot. Only non-None values are applied."""
        lot = await MaterialLotService.lock_lot(session, lot_id)

        if lot.status == "quarantine":
            raise ValidationException(message="A quarantined lot cannot be edited; release it first")
        if kwargs.get("status") == "quarantine" and lot.status != "quarantine":
            raise ValidationException(message="Use the quality quarantine action to quarantine a lot")
        from mes.core.quality.sampling_cycles import has_quality_hold, record_infeasible_plans, start_cycle

        if (lot.status == "quarantine" or await has_quality_hold(session, lot)) and (
            kwargs.get("status") not in (None, lot.status)
            or (kwargs.get("quantity_on_hand") is not None and kwargs["quantity_on_hand"] != lot.quantity_on_hand)
        ):
            raise ValidationException(message="Use the quality release action to change a quarantined lot")
        previous_quantity = lot.quantity_on_hand

        if lot.is_unit_tracked and kwargs.get("quantity_on_hand") is not None:
            raise UnitTrackedRestrictionException(
                lot.lot_number, "quantity cannot be changed",
            )

        new_number = kwargs.get("lot_number")
        if new_number is not None and new_number != lot.lot_number:
            existing = await session.execute(
                select(MaterialLot).where(
                    MaterialLot.lot_number == new_number,
                    MaterialLot.id != lot_id,
                )
            )
            if existing.scalar_one_or_none() is not None:
                raise DuplicateLotNumberException(new_number)

        if "supplier_id" in kwargs:
            supplier_id = kwargs.pop("supplier_id")
            if supplier_id is None:
                lot.supplier_id = None
                lot.supplier_rel = None
                lot.supplier = None
            else:
                supplier = await SupplierService.get_supplier(session, supplier_id)
                lot.supplier_id = supplier.id
                lot.supplier_rel = supplier
                lot.supplier = supplier.name
            kwargs.pop("supplier", None)
        elif "supplier" in kwargs:
            supplier_name = kwargs.pop("supplier")
            if supplier_name is None or not supplier_name.strip():
                lot.supplier_id = None
                lot.supplier_rel = None
                lot.supplier = None
            else:
                supplier = await SupplierService.get_or_create_local_supplier(
                    session, supplier_name,
                )
                lot.supplier_id = supplier.id
                lot.supplier_rel = supplier
                lot.supplier = supplier.name

        for key, value in kwargs.items():
            if value is not None:
                setattr(lot, key, value)
        await session.flush()
        if lot.quantity_on_hand > previous_quantity:
            cycle = await start_cycle(session, lot, purpose="initial", actor="system")
            if cycle is not None:
                await record_infeasible_plans(session, lot, cycle, "system")

        logger.info("Updated material lot %s (%s)", lot.id, lot.lot_number)
        return lot


    # ─── Consumption ─────────────────────────────────────────────────

    @staticmethod
    async def consume(
        session: AsyncSession,
        lot_id: UUID,
        *,
        unit_id: UUID | None = None,
        lot_wip_id: UUID | None = None,
        step_id: UUID | None = None,
        quantity_consumed: float | None = None,
        sync_balances: bool = True,
    ) -> MaterialConsumption:
        """
        Record material consumption from a material lot.

        Decrements quantity_on_hand, creates a MaterialConsumption record,
        and marks the lot as 'consumed' if on-hand reaches 0.

        Unless *sync_balances* is False (the caller already decremented a
        specific location), the quantity is also taken from the lot's
        per-location inventory balances so they stay consistent with the lot.
        """
        lot = await MaterialLotService.assert_not_quarantined(session, lot_id)

        if lot.is_unit_tracked:
            if quantity_consumed is None:
                quantity_consumed = 1.0
            elif quantity_consumed != 1:
                raise UnitTrackedRestrictionException(
                    lot.lot_number, "exactly one unit is consumed",
                )
        elif quantity_consumed is None:
            raise InsufficientQuantityException(lot.lot_number, 0.0, lot.quantity_on_hand)
        if lot.status not in ("available", "reserved", "finished"):
            raise MaterialLotNotAvailableException(lot.lot_number, lot.status)

        available = lot.quantity_on_hand
        if quantity_consumed > available:
            raise InsufficientQuantityException(
                lot.lot_number, quantity_consumed, available,
            )

        # Decrement on-hand
        lot.quantity_on_hand -= quantity_consumed
        if lot.quantity_on_hand <= 0:
            lot.quantity_on_hand = 0.0
            lot.status = "consumed"

        if sync_balances:
            await MaterialLotService._decrement_location_balances(
                session, lot.id, quantity_consumed,
            )

        # Create consumption record
        now = datetime.now(timezone.utc)
        consumption = MaterialConsumption(
            material_lot_id=lot.id,
            unit_id=unit_id,
            lot_id=lot_wip_id,
            step_id=step_id,
            quantity_consumed=quantity_consumed,
            consumed_at=now,
            consumed_at_utc=now.replace(tzinfo=None),
        )
        session.add(consumption)
        await session.flush()

        await event_bus.publish(
            material_consumed(
                str(lot.id),
                str(unit_id) if unit_id else None,
                quantity_consumed,
            )
        )
        logger.info(
            "Consumed %.3f from lot %s (%s) → on_hand=%.3f",
            quantity_consumed, lot.id, lot.lot_number, lot.quantity_on_hand,
        )
        return consumption

    @staticmethod
    async def _decrement_location_balances(
        session: AsyncSession, lot_id: UUID, quantity: float,
    ) -> None:
        """Take *quantity* from the lot's location balances, RIP locations first."""
        from mes.core.inventory.models import InventoryBalance, StorageLocation

        rows = (await session.execute(
            select(InventoryBalance, StorageLocation.location_type)
            .join(StorageLocation, StorageLocation.id == InventoryBalance.location_id)
            .where(
                InventoryBalance.material_lot_id == lot_id,
                InventoryBalance.is_active == sql_true(),
                InventoryBalance.quantity_on_hand > 0,
            )
        )).all()
        rows = sorted(
            rows, key=lambda r: (r[1] != "rip", -r[0].quantity_on_hand),
        )

        remaining = quantity
        for balance, _location_type in rows:
            if remaining <= 0:
                break
            taken = min(balance.quantity_on_hand, remaining)
            balance.quantity_on_hand -= taken
            remaining -= taken

    @staticmethod
    async def get_consumptions_for_unit(
        session: AsyncSession, unit_id: UUID,
    ) -> Sequence[MaterialConsumption]:
        """Get all consumption records for a given WIP unit."""
        stmt = (
            select(MaterialConsumption)
            .where(MaterialConsumption.unit_id == unit_id)
            .order_by(MaterialConsumption.consumed_at)
        )
        result = await session.execute(stmt)
        return result.scalars().all()

    @staticmethod
    async def get_consumptions_for_lot(
        session: AsyncSession, lot_wip_id: UUID,
    ) -> Sequence[MaterialConsumption]:
        """Get all consumption records for a given WIP lot."""
        stmt = (
            select(MaterialConsumption)
            .where(MaterialConsumption.lot_id == lot_wip_id)
            .order_by(MaterialConsumption.consumed_at)
        )
        result = await session.execute(stmt)
        return result.scalars().all()


class SupplierService:
    """CRUD and ERP upsert operations for suppliers."""

    @staticmethod
    async def list_suppliers(
        session: AsyncSession,
        params: PaginationParams,
    ) -> tuple[Sequence[Supplier], str | None, bool]:
        stmt = select(Supplier).where(Supplier.is_active == sql_true()).order_by(Supplier.name)
        return await paginate_query(session, stmt, Supplier, params)

    @staticmethod
    async def get_supplier(session: AsyncSession, supplier_id: UUID) -> Supplier:
        result = await session.execute(
            select(Supplier).where(
                Supplier.id == supplier_id,
                Supplier.is_active == sql_true(),
            )
        )
        supplier = result.scalar_one_or_none()
        if supplier is None:
            raise NotFoundException(resource="Supplier", resource_id=str(supplier_id))
        return supplier

    @staticmethod
    async def create_supplier(session: AsyncSession, **kwargs: Any) -> Supplier:
        name = kwargs["name"].strip()
        supplier = await SupplierService.get_local_supplier_by_name(session, name)
        if supplier is not None:
            raise ConflictException(message=f"Supplier '{name}' already exists")
        supplier = Supplier(name=name, description=kwargs.get("description"))
        session.add(supplier)
        await session.flush()
        return supplier

    @staticmethod
    async def import_supplier(session: AsyncSession, **kwargs: Any) -> Supplier:
        if kwargs["source_system"] == "local":
            return await SupplierService.create_supplier(session, **kwargs)
        existing = await session.execute(select(Supplier).where(
            Supplier.source_system == kwargs["source_system"],
            Supplier.external_id == kwargs["external_id"],
        ))
        if existing.scalar_one_or_none() is not None:
            raise ConflictException(message="Supplier source identity already exists")
        supplier = Supplier(**kwargs)
        session.add(supplier)
        await session.flush()
        return supplier

    @staticmethod
    async def update_supplier(
        session: AsyncSession, supplier_id: UUID, **kwargs: Any,
    ) -> Supplier:
        supplier = await SupplierService.get_supplier(session, supplier_id)
        for key, value in kwargs.items():
            if key == "name" and value is not None:
                value = value.strip()
            setattr(supplier, key, value)
        await session.flush()
        return supplier

    @staticmethod
    async def delete_supplier(
        session: AsyncSession, supplier_id: UUID,
    ) -> None:
        supplier = await SupplierService.get_supplier(session, supplier_id)
        material_usage = await session.execute(
            select(MaterialDefinition.id).where(
                or_(
                    MaterialDefinition.preferred_supplier_id == supplier_id,
                    MaterialDefinition.suppliers.any(Supplier.id == supplier_id),
                )
            ).limit(1)
        )
        lot_usage = await session.execute(
            select(MaterialLot.id).where(
                MaterialLot.supplier_id == supplier_id,
            ).limit(1)
        )
        if (
            material_usage.scalar_one_or_none() is not None
            or lot_usage.scalar_one_or_none() is not None
        ):
            raise ConflictException(
                message="Cannot delete a supplier assigned to materials or receipt lots",
            )

        supplier.is_active = False
        await session.flush()
        logger.info("Soft-deleted supplier %s (%s)", supplier.id, supplier.name)

    @staticmethod
    async def get_local_supplier_by_name(
        session: AsyncSession, name: str,
    ) -> Supplier | None:
        result = await session.execute(
            select(Supplier).where(
                Supplier.name == name,
                Supplier.source_system == "local",
                Supplier.is_active == sql_true(),
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def get_or_create_local_supplier(
        session: AsyncSession,
        name: str,
        description: str | None = None,
    ) -> Supplier:
        name = name.strip()
        if not name:
            raise ConflictException(message="Supplier name must not be blank")
        supplier = await SupplierService.get_local_supplier_by_name(session, name)
        if supplier is None:
            supplier = Supplier(name=name, description=description)
            session.add(supplier)
            await session.flush()
        elif supplier.description is None and description is not None:
            supplier.description = description
            await session.flush()
        return supplier

    @staticmethod
    async def upsert_erp_supplier(
        session: AsyncSession,
        *,
        source_system: str,
        external_id: str,
        name: str,
        description: str | None,
    ) -> Supplier:
        result = await session.execute(
            select(Supplier).where(
                Supplier.source_system == source_system,
                Supplier.external_id == external_id,
            )
        )
        supplier = result.scalar_one_or_none()
        if supplier is None:
            supplier = Supplier(
                source_system=source_system,
                external_id=external_id,
                name=name,
                description=description,
            )
            session.add(supplier)
        else:
            supplier.name = name
            supplier.description = description
            supplier.is_active = True
        await session.flush()
        return supplier
