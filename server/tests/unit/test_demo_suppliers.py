from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from mes.core.demo import cpg_data, electronics_data, pharma_data
from mes.core.demo.service import _seed_demo_suppliers
from mes.core.material.models import (
    MaterialDefinition,
    Supplier,
    material_suppliers,
)
from mes.core.material.service import MaterialService
from mes.core.uom.models import UnitOfMeasure
from mes.core.wip.models import Unit
from mes.framework.db.base import Base


@pytest.mark.parametrize(
    ("scenario", "prefix", "materials", "material_lots"),
    [
        (
            "CPG orange juice",
            "CPG",
            cpg_data.MATERIALS,
            cpg_data.MATERIAL_LOTS,
        ),
        (
            "SMT electronics",
            "SMT",
            electronics_data.MATERIALS,
            electronics_data.MATERIAL_LOTS,
        ),
        (
            "pharmaceutical",
            "PHARMA",
            pharma_data.MATERIALS,
            pharma_data.MATERIAL_LOTS,
        ),
    ],
)
@pytest.mark.asyncio
async def test_demo_seeds_populate_suppliers_and_material_links(
    scenario: str,
    prefix: str,
    materials: list[dict],
    material_lots: list[dict],
) -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        tables = [
            UnitOfMeasure.__table__,
            MaterialDefinition.__table__,
            Supplier.__table__,
            material_suppliers,
        ]
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda sync_connection: Base.metadata.create_all(
                    sync_connection, tables=tables,
                )
            )

        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            uom = UnitOfMeasure(symbol="EA", name="Each", uom_type="count")
            session.add(uom)
            await session.flush()

            material_ids: dict[str, UUID] = {}
            db_codes: dict[str, str] = {}
            for material in materials:
                db_code = f"{prefix}-{material['code']}"
                db_codes[material["code"]] = db_code
                seeded_material = MaterialDefinition(
                    name=material["name"],
                    code=db_code,
                    uom_id=uom.id,
                )
                session.add(seeded_material)
                await session.flush()
                material_ids[material["code"]] = seeded_material.id

            expected_pairs = {
                (lot["material_code"], lot["supplier"].strip())
                for lot in material_lots
                if lot.get("supplier")
            }
            expected_suppliers = {name for _, name in expected_pairs}

            counts = await _seed_demo_suppliers(
                session,
                scenario=scenario,
                materials=materials,
                material_ids=material_ids,
                material_lots=material_lots,
            )
            assert counts == (len(expected_suppliers), len(expected_pairs))

            supplier_result = await session.execute(
                select(Supplier).where(Supplier.name.in_(expected_suppliers))
            )
            suppliers = {supplier.name: supplier for supplier in supplier_result.scalars()}
            assert set(suppliers) == expected_suppliers
            assert all(supplier.source_system == "local" for supplier in suppliers.values())
            assert all(supplier.description for supplier in suppliers.values())

            supplier_ids_by_name = {
                name: supplier.id for name, supplier in suppliers.items()
            }
            for material_code in {code for code, _ in expected_pairs}:
                material = await MaterialService.get_material(
                    session, material_ids[material_code],  # type: ignore[arg-type]
                )
                expected_ids = {
                    supplier_ids_by_name[name]
                    for code, name in expected_pairs
                    if code == material_code
                }
                assert set(material.supplier_ids) == expected_ids
                assert material.preferred_supplier_id in expected_ids

            first_supplier_name = next(iter(expected_suppliers))
            supplier_result = await session.execute(
                select(Supplier)
                .where(Supplier.name == first_supplier_name)
                .options(selectinload(Supplier.materials))
            )
            supplier = supplier_result.scalar_one()
            expected_material_codes = {
                db_codes[code]
                for code, name in expected_pairs
                if name == first_supplier_name
            }
            assert {material.code for material in supplier.materials} == expected_material_codes

            repeated_counts = await _seed_demo_suppliers(
                session,
                scenario=scenario,
                materials=materials,
                material_ids=material_ids,
                material_lots=material_lots,
            )
            assert repeated_counts == counts
            all_suppliers = await session.execute(select(Supplier))
            assert len(all_suppliers.scalars().all()) == len(expected_suppliers)
    finally:
        await engine.dispose()
