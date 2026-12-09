from __future__ import annotations

import importlib.util
from pathlib import Path
from uuid import UUID

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mes.config import settings
from mes.core.inventory import routes as inventory_routes
from mes.core.inventory.models import InventoryBalance, InventoryTransaction, StorageLocation
from mes.core.material import routes as material_routes
from mes.core.material.models import (
    MaterialDefinition, MaterialLot, MaterialLotQualityEvent, Supplier, material_suppliers,
)
from mes.core.material.service import MaterialLotService
from mes.core.quality.sampling_models import SamplingCycle, SamplingCycleResult, SamplingInspection, SamplingPlan, sampling_plan_materials
from mes.core.uom.models import UnitOfMeasure
from mes.framework.api.exceptions import register_exception_handlers
from mes.framework.auth.dependencies import get_current_user
from mes.framework.auth.models import User
from mes.framework.auth.service import AuthService
from mes.framework.db.base import Base
from mes.framework.db.session import get_db_session


@pytest.mark.asyncio
async def test_manual_quarantine_release_audit_and_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [
        UnitOfMeasure.__table__, MaterialDefinition.__table__, Supplier.__table__, material_suppliers,
        MaterialLot.__table__, SamplingPlan.__table__, sampling_plan_materials, SamplingInspection.__table__,
        SamplingCycle.__table__, SamplingCycleResult.__table__,
        MaterialLotQualityEvent.__table__, StorageLocation.__table__, InventoryBalance.__table__,
        InventoryTransaction.__table__,
    ]
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(material_routes.router)
    app.include_router(inventory_routes.router)

    async def session_override():
        async with factory() as session:
            yield session

    actor = User(username="operator")
    app.dependency_overrides[get_db_session] = session_override
    app.dependency_overrides[get_current_user] = lambda: actor
    monkeypatch.setattr(settings, "AUTH_MODE", "local")
    monkeypatch.setattr(AuthService, "get_user_permissions", staticmethod(
        lambda user: ["inventory.*", "material.*"] if user.username == "operator" else ["*"],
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
            lot = MaterialLot(material_id=material.id, lot_number="LOT-Q", quantity_on_hand=10, status="reserved")
            receiving = StorageLocation(code="REC", name="Receiving", location_type="receiving")
            storage = StorageLocation(code="STO", name="Storage", location_type="storage")
            rip = StorageLocation(code="RIP", name="RIP", location_type="rip")
            session.add_all([lot, receiving, storage, rip])
            await session.flush()
            session.add(InventoryBalance(material_lot_id=lot.id, location_id=receiving.id, quantity_on_hand=10))
            await session.commit()
            lot_id, rec_id, storage_id, rip_id = map(str, (lot.id, receiving.id, storage.id, rip.id))

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            base = f"/api/v1/material-lots/{lot_id}"
            assert (await client.post(f"{base}/quarantine", json={"comment": "  "})).status_code == 422
            response = await client.post(f"{base}/quarantine", json={"comment": "Damage observed"})
            assert response.status_code == 200 and response.json()["data"]["status"] == "quarantine"
            assert (await client.post(f"{base}/quarantine", json={"comment": "Repeat"})).status_code == 200
            assert (await client.patch(base, json={"status": "available"})).status_code == 422
            assert (await client.patch(base, json={"quantity_on_hand": 0})).status_code == 422
            assert (await client.patch(base, json={"lot_number": "CHANGED"})).status_code == 422
            assert (await client.patch(base, json={"supplier": "Other"})).status_code == 422
            assert (await client.post(f"{base}/release-quarantine", json={"comment": "Approved"})).status_code == 403
            assert (await client.post("/api/v1/inventory/receive", json={
                "material_lot_id": lot_id, "to_location_id": rec_id, "quantity": 1,
            })).status_code == 422

            movement = {"material_lot_id": lot_id, "from_location_id": rec_id, "to_location_id": rip_id, "quantity": 1}
            for operation in ("pick", "move", "putaway"):
                assert (await client.post(f"/api/v1/inventory/{operation}", json=movement)).status_code >= 400
            for operation in ("consume", "ship"):
                assert (await client.post(f"/api/v1/inventory/{operation}", json=movement)).status_code >= 400
            assert (await client.post(f"{base}/consume", json={"quantity_consumed": 1})).status_code >= 400
            for quantity in (0, 10, 11):
                assert (await client.post("/api/v1/inventory/adjust", json={
                    "material_lot_id": lot_id, "location_id": rec_id, "quantity": quantity, "reason": "correction",
                })).status_code == 422
            movement["to_location_id"] = storage_id
            for operation in ("putaway", "move", "pick"):
                assert (await client.post(f"/api/v1/inventory/{operation}", json=movement)).status_code == 422
            lot = (await client.get(base)).json()["data"]
            assert lot["lot_number"] == "LOT-Q" and lot["quantity_on_hand"] == 10
            transactions = await client.get("/api/v1/inventory/transactions", params={"material_lot_id": lot_id})
            assert transactions.json()["data"] == []
            assert len((await client.get(f"{base}/quality-history")).json()["data"]) == 1

            actor.username = "quality"
            response = await client.post(f"{base}/release-quarantine", json={"comment": "Approved after review"})
            assert response.status_code == 200 and response.json()["data"]["status"] == "reserved"
            events = (await client.get(f"{base}/quality-history")).json()["data"]
            assert [(event["action"], event["actor"], event["comment"]) for event in events] == [
                ("release", "quality", "Approved after review"),
                ("quarantine", "operator", "Damage observed"),
            ]
            assert (await client.post(f"{base}/release-quarantine", json={"comment": "Again"})).status_code == 422
            assert len((await client.get(f"{base}/quality-history")).json()["data"]) == 2
        async with factory() as session:
            await MaterialLotService.quarantine(
                session, UUID(lot_id), source="operator", actor="quality", comment="Rollback test",
            )
            await session.rollback()
        async with factory() as session:
            unchanged = await session.get(MaterialLot, UUID(lot_id))
            assert unchanged is not None and unchanged.status == "reserved"
            assert len((await material_routes.material_lot_quality_history(
                UUID(lot_id), None, 10, session, None,
            ))["data"]) == 2
            unchanged.status = "finished"
            await session.commit()
            await MaterialLotService.quarantine(
                session, UUID(lot_id), source="operator", actor="quality", comment="Check",
            )
            await MaterialLotService.release_quarantine(
                session, UUID(lot_id), actor="quality", comment="Cleared",
            )
            await session.commit()
            assert unchanged.status == "finished"
    finally:
        await engine.dispose()


def test_quarantine_status_migration() -> None:
    path = Path(__file__).parents[2] / "alembic" / "versions" / "20261203_0004_lot_quarantine_status.py"
    spec = importlib.util.spec_from_file_location("quarantine_status_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("CREATE TABLE material_lots (id CHAR(32) PRIMARY KEY, status VARCHAR(20))"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                assert "quarantine_previous_status" in {column["name"] for column in sa.inspect(connection).get_columns("material_lots")}
                connection.execute(sa.text("INSERT INTO material_lots (id, status) VALUES ('1', 'quarantine')"))
                with pytest.raises(RuntimeError, match="Release quarantined lots"):
                    migration.downgrade()
                connection.execute(sa.text("DELETE FROM material_lots WHERE id = '1'"))
                migration.downgrade()
                assert "quarantine_previous_status" not in {column["name"] for column in sa.inspect(connection).get_columns("material_lots")}
    finally:
        engine.dispose()
