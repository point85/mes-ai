"""
MAT-MGMT: REST API routes for material management.

Endpoints:
- GET    /api/v1/suppliers                        List suppliers
- POST   /api/v1/suppliers                        Create a local supplier
- PATCH  /api/v1/suppliers/{supplier_id}           Update a supplier
- DELETE /api/v1/suppliers/{supplier_id}           Soft-delete an unused supplier
- GET    /api/v1/materials                        List materials (optional type filter)
- POST   /api/v1/materials                        Create a material definition
- GET    /api/v1/materials/{material_id}           Get a material by ID
- PATCH  /api/v1/materials/{material_id}           Update a material
- DELETE /api/v1/materials/{material_id}           Soft-delete a material
- GET    /api/v1/material-lots                     List material lots
- POST   /api/v1/material-lots                     Create a material lot
- GET    /api/v1/material-lots/{lot_id}            Get a material lot by ID
- PATCH  /api/v1/material-lots/{lot_id}            Update a material lot
- POST   /api/v1/material-lots/{lot_id}/consume    Consume material from lot
- GET    /api/v1/units/{unit_id}/consumed-materials  Get consumed materials for a unit
- GET    /api/v1/lots/{lot_id}/consumed-materials   Get consumed materials for a WIP lot
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload
from sqlalchemy import true as sql_true

from mes.framework.api.pagination import PaginationParams, get_pagination_params
from mes.framework.api.exceptions import ValidationException
from mes.framework.api.responses import list_response, success_response
from mes.framework.auth.dependencies import require_permission
from mes.framework.auth.models import User
from mes.framework.db import get_db_session

from .schemas import (
    ConsumeRequest,
    ConsumptionRead,
    MaterialCreate,
    MaterialLotCreate,
    MaterialLotQualityAction,
    MaterialLotRead,
    MaterialLotUpdate,
    MaterialRead,
    MaterialUpdate,
    SupplierCreate,
    SupplierImport,
    SupplierRead,
    SupplierUpdate,
)
from .models import MaterialDefinition, MaterialLotQualityEvent, Supplier, material_suppliers
from .service import MaterialLotService, MaterialService, SupplierService

router = APIRouter(prefix="/api/v1", tags=["Material Management"])
mat_svc = MaterialService
lot_svc = MaterialLotService
supplier_svc = SupplierService


# ═══════════════════════════════════════════════════════════════════
# Supplier endpoints
# ═══════════════════════════════════════════════════════════════════


@router.get("/suppliers")
async def list_suppliers(
    params: PaginationParams = Depends(get_pagination_params),
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
):
    """List active suppliers."""
    items, cursor, has_more = await supplier_svc.list_suppliers(session, params)
    return list_response(
        [SupplierRead.model_validate(item).model_dump() for item in items],
        cursor=cursor,
        limit=params.limit,
        has_more=has_more,
    )


@router.get("/suppliers/material-directory")
async def supplier_material_directory(
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
):
    """Return all active suppliers and their active material associations."""
    suppliers = (await session.execute(
        select(Supplier).options(noload(Supplier.materials))
        .where(Supplier.is_active == sql_true()).order_by(Supplier.name, Supplier.id),
    )).scalars().all()
    associations = await session.execute(
        select(MaterialDefinition.id, MaterialDefinition.name, MaterialDefinition.code, Supplier.id)
        .join(material_suppliers, material_suppliers.c.material_id == MaterialDefinition.id)
        .join(Supplier, Supplier.id == material_suppliers.c.supplier_id)
        .where(MaterialDefinition.is_active == sql_true(), Supplier.is_active == sql_true())
        .order_by(MaterialDefinition.name, MaterialDefinition.code, Supplier.name, Supplier.id),
    )
    materials: dict[UUID, dict[str, Any]] = {}
    for material_id, name, code, supplier_id in associations:
        if material_id not in materials:
            materials[material_id] = {"id": material_id, "name": name, "code": code, "supplier_ids": []}
        materials[material_id]["supplier_ids"].append(supplier_id)
    return success_response({
        "suppliers": [SupplierRead.model_validate(item).model_dump() for item in suppliers],
        "materials": list(materials.values()),
    })


@router.post("/suppliers", status_code=201)
async def create_supplier(
    body: SupplierCreate,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.create")),
):
    """Create a local supplier."""
    supplier = await supplier_svc.create_supplier(session, **body.model_dump())
    await session.commit()
    return success_response(SupplierRead.model_validate(supplier).model_dump())


@router.post("/suppliers/import", status_code=201)
async def import_supplier(
    body: SupplierImport,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.create")),
    _erp_user: User = Depends(require_permission("erp.integration")),
):
    """Create an imported supplier, retaining its ERP identity when applicable."""
    if body.source_system == "local":
        raise ValidationException(message="Use the local supplier endpoint for local suppliers")
    supplier = await supplier_svc.import_supplier(session, **body.model_dump())
    await session.commit()
    return success_response(SupplierRead.model_validate(supplier).model_dump())


@router.patch("/suppliers/{supplier_id}")
async def update_supplier(
    supplier_id: UUID,
    body: SupplierUpdate,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.update")),
):
    """Update a supplier."""
    supplier = await supplier_svc.update_supplier(
        session, supplier_id, **body.model_dump(exclude_unset=True),
    )
    await session.commit()
    return success_response(SupplierRead.model_validate(supplier).model_dump())


@router.delete("/suppliers/{supplier_id}", status_code=204)
async def delete_supplier(
    supplier_id: UUID,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.delete")),
):
    """Soft-delete a supplier that is not associated with materials or receipt lots."""
    await supplier_svc.delete_supplier(session, supplier_id)
    await session.commit()


# ═══════════════════════════════════════════════════════════════════
# MaterialDefinition endpoints
# ═══════════════════════════════════════════════════════════════════


@router.get("/materials")
async def list_materials(
    material_type: str | None = Query(None, description="Filter by type: raw, intermediate, finished"),
    params: PaginationParams = Depends(get_pagination_params),
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
):
    """List active material definitions with optional type filter."""
    items, cursor, has_more = await mat_svc.list_materials(
        session, params, material_type=material_type,
    )
    return list_response(
        [MaterialRead.model_validate(m).model_dump() for m in items],
        cursor=cursor,
        limit=params.limit,
        has_more=has_more,
    )


@router.get("/materials/{material_id}")
async def get_material(
    material_id: UUID,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
):
    """Get a material definition by ID."""
    material = await mat_svc.get_material(session, material_id)
    return success_response(MaterialRead.model_validate(material).model_dump())


@router.post("/materials", status_code=201)
async def create_material(
    body: MaterialCreate,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.create")),
):
    """Create a new material definition."""
    material = await mat_svc.create_material(session, **body.model_dump())
    await session.commit()
    return success_response(MaterialRead.model_validate(material).model_dump())


@router.patch("/materials/{material_id}")
async def update_material(
    material_id: UUID,
    body: MaterialUpdate,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.update")),
):
    """Update a material definition."""
    material = await mat_svc.update_material(
        session, material_id, **body.model_dump(exclude_unset=True),
    )
    await session.commit()
    return success_response(MaterialRead.model_validate(material).model_dump())


@router.delete("/materials/{material_id}", status_code=204)
async def delete_material(
    material_id: UUID,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.delete")),
):
    """Soft-delete a material definition."""
    await mat_svc.delete_material(session, material_id)
    await session.commit()


# ═══════════════════════════════════════════════════════════════════
# MaterialLot endpoints
# ═══════════════════════════════════════════════════════════════════


@router.get("/material-lots")
async def list_material_lots(
    material_id: UUID | None = Query(None, description="Filter by material ID"),
    material_code: str | None = Query(None, description="Filter by material code"),
    status: str | None = Query(None, description="Filter by status"),
    lot_number: str | None = Query(None, description="Filter by exact lot / serial number"),
    params: PaginationParams = Depends(get_pagination_params),
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
):
    """List active material lots with optional filters."""
    items, cursor, has_more = await lot_svc.list_lots(
        session, params, material_id=material_id, material_code=material_code, status=status,
        lot_number=lot_number,
    )
    return list_response(
        [MaterialLotRead.model_validate(lot).model_dump() for lot in items],
        cursor=cursor,
        limit=params.limit,
        has_more=has_more,
    )


@router.get("/material-lots/{lot_id}")
async def get_material_lot(
    lot_id: UUID,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
):
    """Get a material lot by ID."""
    lot = await lot_svc.get_lot(session, lot_id)
    return success_response(MaterialLotRead.model_validate(lot).model_dump())


@router.get("/material-lots/{lot_id}/quality-history")
async def material_lot_quality_history(
    lot_id: UUID,
    cursor: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
):
    """Return inventory quality transitions, newest first."""
    await lot_svc.get_lot(session, lot_id)
    query = select(MaterialLotQualityEvent).where(MaterialLotQualityEvent.lot_id == lot_id)
    if cursor is not None:
        anchor = await session.get(MaterialLotQualityEvent, cursor)
        if anchor is None or anchor.lot_id != lot_id:
            raise ValidationException(message="Invalid quality history cursor")
        query = query.where(or_(
            MaterialLotQualityEvent.created_at < anchor.created_at,
            and_(
                MaterialLotQualityEvent.created_at == anchor.created_at,
                MaterialLotQualityEvent.id < anchor.id,
            ),
        ))
    result = await session.execute(query.order_by(
        MaterialLotQualityEvent.created_at.desc(), MaterialLotQualityEvent.id.desc(),
    ).limit(limit + 1))
    records = list(result.scalars().all())
    has_more = len(records) > limit
    records = records[:limit]
    return list_response(
        [{
            "id": item.id, "lot_id": item.lot_id, "action": item.action,
            "source": item.source, "actor": item.actor, "comment": item.comment,
            "inspection_id": item.inspection_id, "created_at": item.created_at,
        } for item in records],
        cursor=str(records[-1].id) if has_more else None,
        limit=limit,
        has_more=has_more,
    )


@router.post("/material-lots", status_code=201)
async def create_material_lot(
    body: MaterialLotCreate,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("inventory.create")),
):
    """Create a new material lot (receive material into inventory)."""
    lot = await lot_svc.create_lot(session, **body.model_dump())
    await session.commit()
    return success_response(MaterialLotRead.model_validate(lot).model_dump())


@router.patch("/material-lots/{lot_id}")
async def update_material_lot(
    lot_id: UUID,
    body: MaterialLotUpdate,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("inventory.update")),
):
    """Update a material lot."""
    lot = await lot_svc.update_lot(
        session, lot_id, **body.model_dump(exclude_unset=True),
    )
    await session.commit()
    return success_response(MaterialLotRead.model_validate(lot).model_dump())


@router.post("/material-lots/{lot_id}/quarantine")
async def quarantine_material_lot(
    lot_id: UUID,
    body: MaterialLotQualityAction,
    session: AsyncSession = Depends(get_db_session),
    user: User = Depends(require_permission("inventory.update")),
):
    lot = await lot_svc.quarantine(
        session, lot_id, source="operator", actor=user.username, comment=body.comment,
    )
    await session.commit()
    return success_response(MaterialLotRead.model_validate(lot).model_dump())


@router.post("/material-lots/{lot_id}/release-quarantine")
async def release_material_lot_quarantine(
    lot_id: UUID,
    body: MaterialLotQualityAction,
    session: AsyncSession = Depends(get_db_session),
    user: User = Depends(require_permission("quality.release")),
):
    lot = await lot_svc.release_quarantine(session, lot_id, actor=user.username, comment=body.comment)
    await session.commit()
    return success_response(MaterialLotRead.model_validate(lot).model_dump())


# ─── Consumption ─────────────────────────────────────────────────


@router.post("/material-lots/{lot_id}/consume", status_code=201)
async def consume_material(
    lot_id: UUID,
    body: ConsumeRequest,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.consume")),
):
    """Consume material from a lot against a WIP unit or lot."""
    consumption = await lot_svc.consume(
        session,
        lot_id,
        unit_id=body.unit_id,
        lot_wip_id=body.lot_id,
        step_id=body.step_id,
        quantity_consumed=body.quantity_consumed,
    )
    await session.commit()
    return success_response(ConsumptionRead.model_validate(consumption).model_dump())


@router.get("/units/{unit_id}/consumed-materials")
async def get_consumed_materials(
    unit_id: UUID,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
):
    """Get all materials consumed by a WIP unit (genealogy / traceability)."""
    items = await lot_svc.get_consumptions_for_unit(session, unit_id)
    return success_response(
        [ConsumptionRead.model_validate(c).model_dump() for c in items],
    )


@router.get("/lots/{lot_id}/consumed-materials")
async def get_lot_consumed_materials(
    lot_id: UUID,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
):
    """Get all materials consumed by a WIP lot (genealogy / traceability)."""
    items = await lot_svc.get_consumptions_for_lot(session, lot_id)
    return success_response(
        [ConsumptionRead.model_validate(c).model_dump() for c in items],
    )
