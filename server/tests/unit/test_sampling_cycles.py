from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.dialects import mssql
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mes.config import settings
from mes.core.inventory import routes as inventory_routes
from mes.core.inventory.models import InventoryBalance, InventoryTransaction, StorageLocation
from mes.core.material import routes as material_routes
from mes.core.material.models import MaterialDefinition, MaterialLot, MaterialLotQualityEvent, Supplier, material_suppliers
from mes.core.material.service import MaterialLotService
from mes.core.quality import sampling_routes
from mes.core.quality.sampling_calculations import InfeasibleSamplingPlan
from mes.core.quality.sampling_cycles import current_cycle, cycle_design, has_quality_hold, record_infeasible_plans, start_cycle
from mes.core.quality.sampling_models import (
    SamplingCycle, SamplingCycleResult, SamplingInspection, SamplingPlan, sampling_plan_materials,
)
from mes.core.uom.models import UnitOfMeasure
from mes.framework.api.exceptions import ValidationException
from mes.framework.api.exceptions import register_exception_handlers
from mes.framework.auth.dependencies import get_current_user
from mes.framework.auth.models import User
from mes.framework.db.base import Base
from mes.framework.db.session import get_db_session


@pytest.mark.asyncio
async def test_sql_server_lot_lock_uses_update_lock() -> None:
    session = MagicMock()
    session.get_bind.return_value.dialect.name = "mssql"
    session.scalar = AsyncMock(return_value=SimpleNamespace())
    await MaterialLotService.lock_lot(session, uuid4())
    statement = session.scalar.await_args.args[0]
    assert "WITH (UPDLOCK, ROWLOCK)" in str(statement.compile(dialect=mssql.dialect()))


@pytest.mark.asyncio
async def test_cycle_freezes_plan_settings_and_quantity() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [
        UnitOfMeasure.__table__, MaterialDefinition.__table__, Supplier.__table__, material_suppliers,
        MaterialLot.__table__, SamplingPlan.__table__, sampling_plan_materials,
        SamplingInspection.__table__, SamplingCycle.__table__, SamplingCycleResult.__table__,
    ]
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with factory() as session:
            uom = UnitOfMeasure(symbol="EA", name="Each", uom_type="count")
            session.add(uom)
            await session.flush()
            material = MaterialDefinition(code="MAT", name="Material", uom_id=uom.id)
            session.add(material)
            await session.flush()
            lot = MaterialLot(material_id=material.id, lot_number="LOT", quantity_on_hand=10)
            plan = SamplingPlan(
                name="First", characteristic="Seal", plugin_id="sampling-z14",
                parameters={"aql": 0.01}, sampling_unit_size=1, materials=[material],
            )
            session.add_all([lot, plan])
            await session.flush()
            lot_id, plan_id = lot.id, plan.id
            assert await has_quality_hold(session, lot)
            cycle = await start_cycle(session, await MaterialLotService.lock_lot(session, lot_id), purpose="initial", actor="operator")
            assert cycle is not None
            assert await has_quality_hold(session, lot)
            await session.commit()
            first_cycle_id = cycle.id
            plan.name = "Changed"
            plan.parameters = {"aql": 0.02}
            lot.quantity_on_hand = 20
            await session.commit()
            saved = await current_cycle(session, lot_id)
            assert saved is not None and saved.id == first_cycle_id
            assert saved.quantity == 10
            assert saved.plans[0]["id"] == str(plan_id)
            assert saved.plans[0]["name"] == "First"
            assert saved.plans[0]["parameters"] == {"aql": 0.01}
            saved.state = "passed"
            await session.flush()
            assert not await has_quality_hold(session, lot)
            second = await start_cycle(session, await MaterialLotService.lock_lot(session, lot_id), purpose="retest", actor="operator")
            assert second is not None and second.quantity == 20
            assert await has_quality_hold(session, lot)
            assert second.plans[0]["name"] == "Changed"
            await session.commit()
            assert (await current_cycle(session, lot_id)).id == second.id
            plan.is_active = False
            await session.commit()
            with pytest.raises(ValidationException, match="no sampling plans"):
                await start_cycle(session, await MaterialLotService.lock_lot(session, lot_id), purpose="retest", actor="operator")
            assert (await current_cycle(session, lot_id)).id == second.id
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["operator", "automatic", "missing", "ambiguous"])
async def test_infeasible_retest_respects_quarantine_origin(
    monkeypatch: pytest.MonkeyPatch, source: str,
) -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [
        UnitOfMeasure.__table__, MaterialDefinition.__table__, Supplier.__table__, material_suppliers,
        MaterialLot.__table__, SamplingPlan.__table__, sampling_plan_materials,
        SamplingInspection.__table__, SamplingCycle.__table__, SamplingCycleResult.__table__,
        MaterialLotQualityEvent.__table__, InventoryTransaction.__table__,
    ]
    factory = async_sessionmaker(engine, expire_on_commit=False)

    def infeasible(**_: object) -> dict:
        raise InfeasibleSamplingPlan("No feasible plan")

    monkeypatch.setattr(sampling_routes, "_adapter", lambda _plugin: infeasible)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with factory() as session:
            uom = UnitOfMeasure(symbol="EA", name="Each", uom_type="count")
            session.add(uom)
            await session.flush()
            material = MaterialDefinition(code="MAT", name="Material", uom_id=uom.id)
            session.add(material)
            await session.flush()
            lot = MaterialLot(material_id=material.id, lot_number="LOT", quantity_on_hand=10)
            plan = SamplingPlan(
                name="Plan A", characteristic="Seal", plugin_id="sampling-z14",
                parameters={"aql": 0.01, "alpha": 0.05, "limiting_quality": 0.1, "beta": 0.1},
                sampling_unit_size=1, materials=[material],
            )
            session.add_all([lot, plan])
            await session.flush()
            if source in ("automatic", "ambiguous"):
                failed = SamplingInspection(
                    lot_id=lot.id, plan_id=plan.id, lot_number=lot.lot_number, material_name=material.name,
                    plan_name=plan.name, characteristic=plan.characteristic, inspector="operator",
                    passed=False, plan_parameters={}, design={}, inputs={}, result={},
                )
                session.add(failed)
                await session.flush()
                await MaterialLotService.quarantine(
                    session, lot.id, source="automatic", actor="operator", inspection_id=failed.id, plan_name=plan.name,
                )
                if source == "ambiguous":
                    automatic_event = await session.scalar(sa.select(MaterialLotQualityEvent))
                    session.add(MaterialLotQualityEvent(
                        lot_id=lot.id, action="quarantine", source="operator", actor="operator",
                        comment="Legacy record", created_at=automatic_event.created_at,
                    ))
                    await session.flush()
            elif source == "operator":
                await MaterialLotService.quarantine(session, lot.id, source="operator", actor="operator", comment="Damaged")
            else:
                lot.status = "quarantine"
                lot.quarantine_previous_status = "available"
                await session.flush()
            cycle = await start_cycle(session, lot, purpose="retest", actor="operator")
            assert cycle is not None
            await record_infeasible_plans(session, lot, cycle, "operator")
            assert cycle.state == "passed"
            assert lot.status == ("available" if source == "automatic" else "quarantine")
            inspection = await session.scalar(sa.select(SamplingInspection).where(SamplingInspection.passed.is_(True)))
            assert inspection is not None
            assert inspection.passed and inspection.inputs == {}
            assert inspection.design["sample_size"] == 0
            assert inspection.result == {"passed": True, "automatic": True, "reason": "infeasible"}
            events = list((await session.scalars(sa.select(MaterialLotQualityEvent))).all())
            assert any(event.comment == "Released due to all IQA tests having been passed." for event in events) == (source == "automatic")
            if source != "automatic":
                await MaterialLotService.release_quarantine(session, lot.id, actor="operator", comment="Reviewed")
                assert lot.status == "available"
            await session.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_measurement_drafts_are_cycle_scoped_and_do_not_evaluate(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [
        UnitOfMeasure.__table__, MaterialDefinition.__table__, Supplier.__table__, material_suppliers,
        MaterialLot.__table__, SamplingPlan.__table__, sampling_plan_materials,
        SamplingInspection.__table__, SamplingCycle.__table__, SamplingCycleResult.__table__,
        MaterialLotQualityEvent.__table__, InventoryTransaction.__table__,
    ]
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(sampling_routes.router)

    async def session_override():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = session_override
    app.dependency_overrides[get_current_user] = lambda: User(username="inspector")
    monkeypatch.setattr(settings, "AUTH_MODE", "none")
    monkeypatch.setattr(sampling_routes, "_adapter", lambda _plugin: (
        lambda **_: {"sample_size": 3, "method": "manual-m", "max_nonconforming": 0.1}
    ))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with factory() as session:
            uom = UnitOfMeasure(symbol="EA", name="Each", uom_type="count")
            session.add(uom)
            await session.flush()
            material = MaterialDefinition(code="MAT", name="Material", uom_id=uom.id)
            session.add(material)
            await session.flush()
            lot = MaterialLot(material_id=material.id, lot_number="LOT", quantity_on_hand=10)
            plans = [SamplingPlan(
                name=name, characteristic="Thickness", plugin_id="sampling-z19",
                parameters={"method": "manual-m", "sample_size": 3, "max_nonconforming": 0.1},
                sampling_unit_size=1, limit_direction="lower", specification_limit=1, materials=[material],
            ) for name in ("Plan A", "Plan B")]
            session.add_all([lot, *plans])
            await session.commit()
            lot_id, plan_id, other_plan_id = str(lot.id), str(plans[0].id), str(plans[1].id)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            cycle_path = f"/api/v1/sampling-plans/cycles/{lot_id}"
            cycle = (await client.post(f"{cycle_path}/start", json={})).json()["data"]["cycle"]
            plan_path = f"/api/v1/sampling-plans/{plan_id}"
            design = (await client.post(f"{plan_path}/inspection-preview", json={"lot_id": lot_id})).json()["data"]
            body = {
                "lot_id": lot_id, "cycle_id": cycle["id"], "design_token": design["design_token"],
                "expected_version": 0, "measurements": ["", "2.123456789", "-"],
            }
            response = await client.put(f"{plan_path}/measurement-draft", json=body)
            assert response.status_code == 200
            assert response.json()["data"]["version"] == 1
            state = (await client.get(cycle_path)).json()["data"]
            assert state["held"] and state["cycle"]["state"] == "pending" and state["cycle"]["results"] == []
            assert state["cycle"]["measurement_drafts"][plan_id]["measurements"] == body["measurements"]
            assert other_plan_id not in state["cycle"]["measurement_drafts"]
            assert (await client.put(f"{plan_path}/measurement-draft", json=body)).status_code == 409
            assert (await client.put(f"{plan_path}/measurement-draft", json={
                **body, "expected_version": 1, "measurements": ["1"],
            })).status_code == 422
            assert (await client.post(f"{plan_path}/inspect", json={
                "lot_id": lot_id, "design_token": design["design_token"],
                "measurements": [2, 3, 4], "draft_version": 0,
            })).status_code == 409
            saved = await client.put(f"{plan_path}/measurement-draft", json={
                **body, "expected_version": 1, "measurements": ["2", "3", "4"],
            })
            assert saved.status_code == 200 and saved.json()["data"]["version"] == 2
            result = await client.post(f"{plan_path}/inspect", json={
                "lot_id": lot_id, "design_token": design["design_token"],
                "measurements": [2, 3, 4], "draft_version": 2,
            })
            assert result.status_code == 200 and result.json()["data"]["passed"]
            state = (await client.get(cycle_path)).json()["data"]
            assert state["cycle"]["measurement_drafts"] == {}
            assert len(state["cycle"]["results"]) == 1
            assert "draft_version" not in state["cycle"]["results"][0]["inputs"]
            assert (await client.put(f"{plan_path}/measurement-draft", json={
                **body, "expected_version": 0,
            })).status_code == 422
            replacement = (await client.post(f"{cycle_path}/start", json={"retest": True})).json()["data"]["cycle"]
            assert replacement["id"] != cycle["id"] and replacement["measurement_drafts"] == {}
            assert (await client.put(f"{plan_path}/measurement-draft", json=body)).status_code == 422
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_cycle_calculation_error_is_not_infeasible(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(**_: object) -> dict:
        raise ValueError("Calculation failed")

    monkeypatch.setattr(sampling_routes, "_adapter", lambda _plugin: broken)
    cycle = SamplingCycle(
        quantity=10, plans=[{
            "id": "00000000-0000-0000-0000-000000000001", "name": "Bad", "description": None,
            "characteristic": "Seal", "severity": None, "plugin_id": "sampling-z14",
            "parameters": {"aql": 0.01, "alpha": 0.05, "limiting_quality": 0.1, "beta": 0.1},
            "sampling_unit_size": 1, "limit_direction": None,
            "specification_limit": None, "uom_consistent": True,
        }],
    )
    with pytest.raises(ValidationException, match="Calculation failed"):
        await cycle_design(cycle, UUID("00000000-0000-0000-0000-000000000001"))


@pytest.mark.asyncio
async def test_initial_hold_retest_release_and_new_receipt(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [
        UnitOfMeasure.__table__, MaterialDefinition.__table__, Supplier.__table__, material_suppliers,
        MaterialLot.__table__, SamplingPlan.__table__, sampling_plan_materials,
        SamplingInspection.__table__, SamplingCycle.__table__, SamplingCycleResult.__table__,
        MaterialLotQualityEvent.__table__, StorageLocation.__table__, InventoryBalance.__table__,
        InventoryTransaction.__table__,
    ]
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(material_routes.router)
    app.include_router(inventory_routes.router)
    app.include_router(sampling_routes.router)

    async def session_override():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = session_override
    app.dependency_overrides[get_current_user] = lambda: User(username="inspector")
    monkeypatch.setattr(settings, "AUTH_MODE", "none")
    monkeypatch.setattr(sampling_routes, "_adapter", lambda _plugin: (
        lambda **_: {"sample_size": 2, "acceptance_number": 0, "rejection_number": 1}
    ))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with factory() as session:
            uom = UnitOfMeasure(symbol="EA", name="Each", uom_type="count")
            session.add(uom)
            await session.flush()
            material = MaterialDefinition(code="MAT", name="Material", uom_id=uom.id)
            session.add(material)
            await session.flush()
            lot = MaterialLot(material_id=material.id, lot_number="LOT", quantity_on_hand=10, status="reserved")
            passing_lot = MaterialLot(material_id=material.id, lot_number="LOT-PASS", quantity_on_hand=10)
            manual_lot = MaterialLot(material_id=material.id, lot_number="LOT-MANUAL", quantity_on_hand=10)
            plans = [SamplingPlan(
                name=name, characteristic="Seal", plugin_id="sampling-z14",
                parameters={"aql": 0.01, "alpha": 0.05, "limiting_quality": 0.1, "beta": 0.1},
                sampling_unit_size=1, materials=[material],
            ) for name in ("Plan A", "Plan B")]
            receiving = StorageLocation(code="REC", name="Receiving", location_type="receiving")
            storage = StorageLocation(code="STO", name="Storage", location_type="storage")
            session.add_all([lot, passing_lot, manual_lot, *plans, receiving, storage])
            await session.flush()
            session.add(InventoryBalance(material_lot_id=lot.id, location_id=receiving.id, quantity_on_hand=10))
            await session.commit()
            lot_id, receiving_id, storage_id = map(str, (lot.id, receiving.id, storage.id))
            passing_lot_id = str(passing_lot.id)
            manual_lot_id = str(manual_lot.id)
            plan_ids = [str(plan.id) for plan in plans]
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            passing_cycle_path = f"/api/v1/sampling-plans/cycles/{passing_lot_id}"
            assert (await client.get(passing_cycle_path)).json()["data"]["held"]
            assert (await client.post(f"{passing_cycle_path}/start", json={})).status_code == 200
            for index, plan_id in enumerate(plan_ids):
                plan_path = f"/api/v1/sampling-plans/{plan_id}"
                preview = await client.post(f"{plan_path}/inspection-preview", json={"lot_id": passing_lot_id})
                assert preview.status_code == 200
                result = await client.post(f"{plan_path}/inspect", json={
                    "lot_id": passing_lot_id, "design_token": preview.json()["data"]["design_token"],
                    "nonconforming": 0,
                })
                assert result.status_code == 200 and result.json()["data"]["passed"]
                assert (await client.get(passing_cycle_path)).json()["data"]["held"] == (index == 0)
            assert (await client.get(f"/api/v1/material-lots/{passing_lot_id}")).json()["data"]["status"] == "available"
            manual_lot_path = f"/api/v1/material-lots/{manual_lot_id}"
            manual_cycle_path = f"/api/v1/sampling-plans/cycles/{manual_lot_id}"
            assert (await client.post(f"{manual_lot_path}/quarantine", json={"comment": "Review"})).status_code == 200
            assert (await client.get(manual_cycle_path)).json()["data"]["quarantined"]
            assert (await client.post(f"{manual_cycle_path}/start", json={})).status_code == 422
            assert (await client.post(f"{manual_cycle_path}/start", json={"retest": True})).status_code == 200
            for plan_id in plan_ids:
                plan_path = f"/api/v1/sampling-plans/{plan_id}"
                preview = await client.post(f"{plan_path}/inspection-preview", json={"lot_id": manual_lot_id})
                assert preview.status_code == 200
                assert (await client.post(f"{plan_path}/inspect", json={
                    "lot_id": manual_lot_id, "design_token": preview.json()["data"]["design_token"],
                    "nonconforming": 0,
                })).status_code == 200
            assert (await client.get(manual_lot_path)).json()["data"]["status"] == "quarantine"
            assert (await client.post(f"{manual_lot_path}/release-quarantine", json={"comment": "Approved"})).status_code == 200
            lot_path = f"/api/v1/material-lots/{lot_id}"
            cycle_path = f"/api/v1/sampling-plans/cycles/{lot_id}"
            consume = {"material_lot_id": lot_id, "from_location_id": receiving_id, "quantity": 1}
            assert (await client.post("/api/v1/inventory/consume", json=consume)).status_code == 422
            assert (await client.get(cycle_path)).json()["data"]["held"]
            cycle = (await client.post(f"{cycle_path}/start", json={})).json()["data"]["cycle"]
            assert cycle["quantity"] == 10 and len(cycle["plans"]) == 2

            async def inspect(plan_id: str, count: int) -> tuple[dict, str]:
                path = f"/api/v1/sampling-plans/{plan_id}"
                preview = await client.post(f"{path}/inspection-preview", json={"lot_id": lot_id})
                assert preview.status_code == 200
                design = preview.json()["data"]
                result = await client.post(f"{path}/inspect", json={
                    "lot_id": lot_id, "design_token": design["design_token"], "nonconforming": count,
                })
                assert result.status_code == 200
                return result.json()["data"], design["design_token"]

            failed, failed_token = await inspect(plan_ids[0], 1)
            assert not failed["passed"]
            assert (await client.get(lot_path)).json()["data"]["status"] == "quarantine"
            assert (await client.post(f"/api/v1/sampling-plans/{plan_ids[0]}/inspect", json={
                "lot_id": lot_id, "design_token": failed_token, "nonconforming": 0,
            })).status_code == 422
            assert (await client.post(f"{cycle_path}/start", json={})).status_code == 422
            preview = await client.post(f"/api/v1/sampling-plans/{plan_ids[1]}/inspection-preview", json={"lot_id": lot_id})
            assert preview.status_code == 200
            assert (await client.post(f"/api/v1/sampling-plans/{plan_ids[1]}/inspect", json={
                "lot_id": lot_id, "design_token": preview.json()["data"]["design_token"], "nonconforming": 0,
            })).status_code == 422
            assert (await client.post(f"{cycle_path}/start", json={"retest": True})).status_code == 200
            await inspect(plan_ids[0], 0)
            assert (await client.get(lot_path)).json()["data"]["status"] == "quarantine"
            _, stale_token = await inspect(plan_ids[1], 0)
            assert (await client.get(lot_path)).json()["data"]["status"] == "reserved"
            audit = (await client.get(f"{lot_path}/quality-history")).json()["data"]
            assert {event["comment"] for event in audit} == {
                "Quarantined due to failure of IQA test Plan A",
                "Released due to all IQA tests having been passed.",
            }
            assert (await client.post("/api/v1/inventory/adjust", json={
                "material_lot_id": lot_id, "location_id": receiving_id, "quantity": 11, "reason": "count correction",
            })).status_code == 201
            assert (await client.get(cycle_path)).json()["data"]["held"]
            assert (await client.post(f"{lot_path}/release-quarantine", json={"comment": "Adjustment override"})).status_code == 200
            response = await client.post("/api/v1/inventory/receive", json={
                "material_lot_id": lot_id, "to_location_id": receiving_id, "quantity": 5,
            })
            assert response.status_code == 201
            state = (await client.get(cycle_path)).json()["data"]
            assert state["held"] and state["cycle"]["quantity"] == 16
            assert (await client.post("/api/v1/inventory/consume", json=consume)).status_code == 422
            assert (await client.post(f"/api/v1/sampling-plans/{plan_ids[1]}/inspect", json={
                "lot_id": lot_id, "design_token": stale_token, "nonconforming": 0,
            })).status_code == 422
            assert (await client.post("/api/v1/inventory/putaway", json={
                **consume, "to_location_id": storage_id,
            })).status_code == 201
            assert (await client.post(f"{lot_path}/release-quarantine", json={"comment": "QA override"})).status_code == 200
            assert not (await client.get(cycle_path)).json()["data"]["held"]
            assert (await client.post("/api/v1/inventory/consume", json=consume)).status_code == 201
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_cycle_start_records_only_confirmed_infeasible_plans(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [
        UnitOfMeasure.__table__, MaterialDefinition.__table__, Supplier.__table__, material_suppliers,
        MaterialLot.__table__, SamplingPlan.__table__, sampling_plan_materials,
        SamplingInspection.__table__, SamplingCycle.__table__, SamplingCycleResult.__table__,
        MaterialLotQualityEvent.__table__, InventoryTransaction.__table__,
    ]
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(sampling_routes.router)

    async def session_override():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = session_override
    app.dependency_overrides[get_current_user] = lambda: User(username="inspector")
    monkeypatch.setattr(settings, "AUTH_MODE", "none")

    def adapter(plugin: str):
        def calculate(**_: object) -> dict:
            if plugin == "sampling-z19":
                raise InfeasibleSamplingPlan("No feasible variable plan")
            raise ValueError("Calculation failed")
        return calculate

    monkeypatch.setattr(sampling_routes, "_adapter", adapter)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with factory() as session:
            uom = UnitOfMeasure(symbol="EA", name="Each", uom_type="count")
            session.add(uom)
            await session.flush()
            material = MaterialDefinition(code="MAT", name="Material", uom_id=uom.id)
            session.add(material)
            await session.flush()
            lot = MaterialLot(material_id=material.id, lot_number="LOT", quantity_on_hand=10)
            parameters = {"aql": 0.01, "alpha": 0.05, "limiting_quality": 0.1, "beta": 0.1}
            impossible = SamplingPlan(
                name="Infeasible", characteristic="Thickness", plugin_id="sampling-z19",
                parameters=parameters, sampling_unit_size=1, limit_direction="lower",
                specification_limit=2, materials=[material],
            )
            broken = SamplingPlan(
                name="Error", characteristic="Seal", plugin_id="sampling-z14",
                parameters=parameters, sampling_unit_size=1, materials=[material],
            )
            session.add_all([lot, impossible, broken])
            unstarted = MaterialLot(material_id=material.id, lot_number="UNSTARTED", quantity_on_hand=10)
            session.add(unstarted)
            await session.commit()
            lot_id, broken_id, impossible_id = map(str, (lot.id, broken.id, impossible.id))
            unstarted_id = str(unstarted.id)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(f"/api/v1/sampling-plans/cycles/{unstarted_id}/start", json={
                "retest": True, "expected_cycle_id": None,
            })
            assert response.status_code == 200 and response.json()["data"]["cycle"]["purpose"] == "retest"
            duplicate_empty = await client.post(f"/api/v1/sampling-plans/cycles/{unstarted_id}/start", json={
                "retest": True, "expected_cycle_id": None,
            })
            assert duplicate_empty.status_code == 422
            state = (await client.post(f"/api/v1/sampling-plans/cycles/{lot_id}/start", json={})).json()["data"]
            assert state["held"] and state["cycle"]["state"] == "pending"
            assert len(state["cycle"]["results"]) == 1
            result = state["cycle"]["results"][0]
            assert result["plan_id"] == impossible_id and result["passed"]
            assert result["result"]["reason"] == "infeasible" and result["inputs"] == {}
            assert result["design"]["sample_size"] == 0
            response = await client.post(f"/api/v1/sampling-plans/{broken_id}/inspection-preview", json={"lot_id": lot_id})
            assert response.status_code == 422 and response.json()["error"]["message"] == "Calculation failed"
            first_id = state["cycle"]["id"]
            stale = await client.post(f"/api/v1/sampling-plans/cycles/{lot_id}/start", json={
                "retest": True, "expected_cycle_id": None,
            })
            assert stale.status_code == 422
            restarted = await client.post(f"/api/v1/sampling-plans/cycles/{lot_id}/start", json={
                "retest": True, "expected_cycle_id": first_id,
            })
            assert restarted.status_code == 200
            second_id = restarted.json()["data"]["cycle"]["id"]
            assert second_id != first_id
            duplicate = await client.post(f"/api/v1/sampling-plans/cycles/{lot_id}/start", json={
                "retest": True, "expected_cycle_id": first_id,
            })
            assert duplicate.status_code == 422
            current = await client.get(f"/api/v1/sampling-plans/cycles/{lot_id}")
            assert current.json()["data"]["cycle"]["id"] == second_id
    finally:
        await engine.dispose()


def test_cycle_migration_round_trip() -> None:
    path = Path(__file__).parents[2] / "alembic" / "versions" / "20261203_0005_sampling_cycles.py"
    spec = importlib.util.spec_from_file_location("sampling_cycle_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            for table in ("material_lots", "sampling_plans", "sampling_inspections"):
                connection.execute(sa.text(f"CREATE TABLE {table} (id CHAR(32) PRIMARY KEY)"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                assert {"sampling_cycles", "sampling_cycle_results"} <= set(sa.inspect(connection).get_table_names())
                migration.downgrade()
                assert "sampling_cycles" not in sa.inspect(connection).get_table_names()
    finally:
        engine.dispose()


def test_measurement_draft_migration_preserves_saved_data() -> None:
    path = Path(__file__).parents[2] / "alembic" / "versions" / "20261207_0001_sampling_measurement_drafts.py"
    spec = importlib.util.spec_from_file_location("measurement_draft_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("CREATE TABLE sampling_cycles (id INTEGER PRIMARY KEY)"))
            connection.execute(sa.text("INSERT INTO sampling_cycles (id) VALUES (1)"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                assert "measurement_drafts" in {column["name"] for column in sa.inspect(connection).get_columns("sampling_cycles")}
                connection.execute(sa.text("UPDATE sampling_cycles SET measurement_drafts = '{}' WHERE id = 1"))
                with pytest.raises(RuntimeError, match="saved measurement drafts"):
                    migration.downgrade()
                connection.execute(sa.text("UPDATE sampling_cycles SET measurement_drafts = NULL WHERE id = 1"))
                migration.downgrade()
                assert "measurement_drafts" not in {column["name"] for column in sa.inspect(connection).get_columns("sampling_cycles")}
    finally:
        engine.dispose()
