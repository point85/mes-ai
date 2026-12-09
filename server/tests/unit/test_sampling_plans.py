from __future__ import annotations

import importlib.util
import math
import statistics
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from scipy.stats import binom, hypergeom, nct, norm
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mes.core.material.models import MaterialDefinition, MaterialLot, MaterialLotQualityEvent, Supplier, material_suppliers
from mes.core.material.routes import material_lot_quality_history
from mes.core.material.service import MaterialService, record_lot_quality_event
from mes.core.inventory.models import InventoryBalance, InventoryTransaction, StorageLocation
from mes.core.inventory.service import InventoryTransactionService
from mes.core.quality import sampling_routes
from mes.core.quality.sampling_calculations import (
    InfeasibleSamplingPlan,
    calculate_attribute, calculate_attribute_risks, calculate_variable, calculate_zero_acceptance,
    evaluate_attribute, evaluate_one_sided_m_statistics, evaluate_one_sided_m_variable, evaluate_two_sided_variable, evaluate_variable,
)
from mes.core.quality.sampling_models import SamplingCycle, SamplingCycleResult, SamplingInspection, SamplingPlan, sampling_plan_materials
from mes.core.uom.models import UnitOfMeasure
from mes.framework.api.exceptions import ValidationException
from mes.framework.api.exceptions import register_exception_handlers
from mes.framework.auth.dependencies import get_current_user
from mes.framework.auth.models import User
from mes.framework.db.base import Base
from mes.framework.db.session import get_db_session
from mes.framework.plugin.manager import PluginManager


def test_attribute_design_meets_both_risks() -> None:
    result = calculate_attribute(
        lot_size=1000, aql=0.01, limiting_quality=0.1, alpha=0.05, beta=0.1,
    )
    n = result["sample_size"]
    c = result["acceptance_number"]
    assert result["rejection_number"] == c + 1
    assert binom.cdf(c, n, 0.01) >= 0.95
    assert binom.cdf(c, n, 0.1) <= 0.1
    assert binom.cdf(c, n - 1, 0.1) > 0.1


def test_inverse_risks_reproduce_attribute_and_zero_acceptance_designs() -> None:
    risks = calculate_attribute_risks(
        lot_size=1000, sample_size=80, acceptance_number=3, aql=0.015, limiting_quality=0.1,
    )
    assert risks["alpha"] == pytest.approx(1 - binom.cdf(3, 80, 0.015))
    assert risks["beta"] == pytest.approx(binom.cdf(3, 80, 0.1))
    assert (calculate_attribute(lot_size=1000, aql=0.015, **risks)["sample_size"]) == 80
    zero_risks = calculate_attribute_risks(
        lot_size=1000, sample_size=20, acceptance_number=0, limiting_quality=0.109,
    )
    assert "alpha" not in zero_risks
    assert calculate_zero_acceptance(lot_size=1000, **zero_risks)["sample_size"] == 20
    finite_risks = calculate_attribute_risks(
        lot_size=50, sample_size=6, acceptance_number=0, aql=0.02, limiting_quality=0.2,
    )
    assert finite_risks["beta"] == pytest.approx(hypergeom.cdf(0, 50, 10, 6))
    finite_design = calculate_attribute(lot_size=50, aql=0.02, **finite_risks)
    assert finite_design["sample_size"] == 6 and finite_design["distribution"] == "hypergeometric"
    with pytest.raises(ValueError, match="cannot be reproduced"):
        calculate_attribute_risks(lot_size=50, sample_size=20, acceptance_number=1, aql=0.01, limiting_quality=0.1)


@pytest.mark.asyncio
async def test_inverse_risk_api_validates_and_converts_lot_quantity(monkeypatch: pytest.MonkeyPatch) -> None:
    from mes.config import settings

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(sampling_routes.router)
    app.dependency_overrides[get_current_user] = lambda: User(username="inspector")
    monkeypatch.setattr(settings, "AUTH_MODE", "none")
    payload = {
        "plugin_id": "sampling-z14", "lot_quantity": 2000, "sampling_unit_size": 2,
        "sample_size": 80, "acceptance_number": 3, "rejection_number": 4,
        "aql": 0.015, "limiting_quality": 0.1,
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/v1/sampling-plans/test", json=payload)
        assert response.status_code == 200
        risks = response.json()["data"]
        assert risks.pop("lot_size") == 1000
        design = calculate_attribute(lot_size=1000, aql=payload["aql"], **risks)
        assert (design["sample_size"], design["acceptance_number"], design["rejection_number"]) == (80, 3, 4)
        for changes in (
            {"rejection_number": 5}, {"sample_size": 1001}, {"sampling_unit_size": 0},
            {"aql": 0.1}, {"lot_quantity": 1},
            {"plugin_id": "sampling-squeglia", "aql": None, "acceptance_number": 1, "rejection_number": 2},
        ):
            assert (await client.post("/api/v1/sampling-plans/test", json={**payload, **changes})).status_code == 422
        zero = await client.post("/api/v1/sampling-plans/test", json={
            **payload, "plugin_id": "sampling-squeglia", "aql": None, "sample_size": 20,
            "acceptance_number": 0, "rejection_number": 1, "limiting_quality": 0.109,
        })
        assert zero.status_code == 200
        assert "alpha" not in zero.json()["data"]
        request = {
            "plugin_id": "sampling-squeglia", "lot_quantity": 2000, "sampling_unit_size": 2,
            "sample_size": 20, "acceptance_number": 0, "rejection_number": 1, "limiting_quality": 0.1,
        }
        response = await client.post("/api/v1/sampling-plans/test", json=request)
        assert response.status_code == 200
        result = response.json()["data"]
        assert result["lot_size"] == 1000 and result["beta"] == pytest.approx(0.9**20)
        assert calculate_zero_acceptance(lot_size=1000, limiting_quality=0.1, beta=result["beta"])["sample_size"] == 20
        assert (await client.post("/api/v1/sampling-plans/test", json={**request, "sample_size": 1001})).status_code == 422


@pytest.mark.asyncio
async def test_zero_acceptance_test_api_calculates_sample_from_beta(monkeypatch: pytest.MonkeyPatch) -> None:
    from mes.config import settings

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(sampling_routes.router)
    app.dependency_overrides[get_current_user] = lambda: User(username="inspector")
    monkeypatch.setattr(settings, "AUTH_MODE", "none")
    monkeypatch.setattr(sampling_routes, "_adapter", lambda _id: calculate_zero_acceptance)
    payload = {"lot_quantity": 2000, "sampling_unit_size": 2, "limiting_quality": 0.1, "beta": 0.1}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for beta, sample_size in ((0.1, 22), (0.05, 29)):
            response = await client.post("/api/v1/sampling-plans/test-zero-acceptance", json={**payload, "beta": beta})
            assert response.status_code == 200
            result = response.json()["data"]
            assert result["lot_size"] == 1000 and result["sample_size"] == sample_size
            assert result["acceptance_number"] == 0 and result["rejection_number"] == 1
            assert result["consumer_acceptance_probability"] <= beta
            assert result == {"lot_size": 1000, **calculate_zero_acceptance(lot_size=1000, limiting_quality=0.1, beta=beta)}
            verified = await client.post("/api/v1/sampling-plans/test", json={
                "plugin_id": "sampling-squeglia", "lot_quantity": payload["lot_quantity"],
                "sampling_unit_size": payload["sampling_unit_size"], "sample_size": result["sample_size"],
                "acceptance_number": 0, "rejection_number": 1, "limiting_quality": payload["limiting_quality"],
            })
            assert verified.status_code == 200
            assert verified.json()["data"]["beta"] == pytest.approx(result["consumer_acceptance_probability"])
        for changes in ({"beta": 0}, {"beta": 1}, {"sampling_unit_size": 0}, {"lot_quantity": 1}, {"limiting_quality": 0}):
            assert (await client.post("/api/v1/sampling-plans/test-zero-acceptance", json={**payload, **changes})).status_code == 422
        impossible = await client.post("/api/v1/sampling-plans/test-zero-acceptance", json={
            **payload, "lot_quantity": 10, "sampling_unit_size": 2, "limiting_quality": 0.01,
        })
        assert impossible.status_code == 422


@pytest.mark.asyncio
async def test_quality_audit_comments_history_and_rollback() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [
        UnitOfMeasure.__table__, MaterialDefinition.__table__, Supplier.__table__, material_suppliers,
        MaterialLot.__table__, SamplingPlan.__table__, SamplingInspection.__table__,
        MaterialLotQualityEvent.__table__,
    ]
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with factory() as session:
            uom = UnitOfMeasure(symbol="EA", name="Each", uom_type="count")
            session.add(uom)
            await session.flush()
            material = MaterialDefinition(code="AUDIT", name="Audit", uom_id=uom.id)
            session.add(material)
            await session.flush()
            lot = MaterialLot(material_id=material.id, lot_number="AUDIT-1", quantity_on_hand=10)
            session.add(lot)
            await session.flush()
            lot_id = lot.id
            plan = SamplingPlan(name="Z1.4-1", characteristic="Seal", plugin_id="sampling-z14", parameters={})
            session.add(plan)
            await session.flush()
            inspection = SamplingInspection(
                lot_id=lot.id, plan_id=plan.id, lot_number=lot.lot_number,
                material_name=material.name, plan_name=plan.name, characteristic=plan.characteristic,
                inspector="inspector", passed=False, plan_parameters={}, design={}, inputs={}, result={},
            )
            session.add(inspection)
            await session.flush()
            record_lot_quality_event(
                session, lot_id=lot.id, action="quarantine", source="automatic", actor="inspector",
                inspection_id=inspection.id, plan_name=plan.name,
            )
            record_lot_quality_event(
                session, lot_id=lot.id, action="release", source="operator", actor="quality",
                comment="  Reviewed deviation  ",
            )
            record_lot_quality_event(
                session, lot_id=lot.id, action="release", source="automatic", actor="inspector",
            )
            await session.commit()
            history = (await material_lot_quality_history(lot.id, None, 10, session, None))["data"]
            assert {event["comment"] for event in history} == {
                "Quarantined due to failure of IQA test Z1.4-1",
                "Reviewed deviation",
                "Released due to all IQA tests having been passed.",
            }
            assert next(event for event in history if event["action"] == "quarantine")["inspection_id"] == inspection.id
            page = await material_lot_quality_history(lot.id, None, 2, session, None)
            assert page["meta"]["pagination"]["has_more"]
            cursor = page["meta"]["pagination"]["cursor"]
            assert cursor is not None
            next_page = await material_lot_quality_history(lot.id, UUID(cursor), 2, session, None)
            assert len(next_page["data"]) == 1
            assert next_page["data"][0]["id"] not in {event["id"] for event in page["data"]}
            with pytest.raises(ValidationException, match="comment"):
                record_lot_quality_event(session, lot_id=lot.id, action="release", source="operator", actor="quality", comment="  ")
            record_lot_quality_event(
                session, lot_id=lot.id, action="quarantine", source="operator", actor="quality", comment="Rollback",
            )
            await session.rollback()
            assert len((await material_lot_quality_history(lot_id, None, 10, session, None))["data"]) == 3
    finally:
        await engine.dispose()


def test_quality_audit_migration_upgrade_and_downgrade() -> None:
    path = Path(__file__).parents[2] / "alembic" / "versions" / "20261203_0003_material_lot_quality_events.py"
    spec = importlib.util.spec_from_file_location("quality_audit_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("CREATE TABLE material_lots (id CHAR(32) PRIMARY KEY)"))
            connection.execute(sa.text("CREATE TABLE sampling_inspections (id CHAR(32) PRIMARY KEY)"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                assert "material_lot_quality_events" in sa.inspect(connection).get_table_names()
                migration.downgrade()
                assert "material_lot_quality_events" not in sa.inspect(connection).get_table_names()
    finally:
        engine.dispose()


def test_reference_case_z14_attribute() -> None:
    # Table plan is n=80, Ac=3 (AQL 1.5%, lot 1,000). Designed plan is n=82, c=3 at LQ 8%.
    assert binom.cdf(3, 80, 0.015) == pytest.approx(0.9674, abs=1e-4)
    plan = calculate_attribute(
        lot_size=1000, aql=0.015, limiting_quality=0.08, alpha=0.05, beta=0.1,
    )
    assert plan["acceptance_number"] == 3
    assert plan["rejection_number"] == 4
    assert 3 <= plan["acceptance_number"]  # d=3 accepted
    assert 4 >= plan["rejection_number"]  # d=4 rejected


def test_reference_case_squeglia_zero_acceptance() -> None:
    plan = calculate_zero_acceptance(lot_size=1000, limiting_quality=0.109, beta=0.1)
    assert plan["sample_size"] == 20
    assert plan["acceptance_number"] == 0
    assert plan["rejection_number"] == 1
    assert 0 <= plan["acceptance_number"]  # d=0 accepted
    assert 1 >= plan["rejection_number"]  # d=1 rejected
    assert 0.99**20 == pytest.approx(0.8179, abs=1e-4)
    assert plan["consumer_acceptance_probability"] == pytest.approx(0.1, abs=1e-3)


def test_reference_case_z19_variable() -> None:
    # Table plan is n=20, k=1.72; the designed plan has similar n and k.
    readings = [
        10.012, 10.025, 10.018, 10.031, 10.009, 10.022, 10.015, 10.028, 10.019, 10.021,
        10.014, 10.026, 10.017, 10.023, 10.011, 10.029, 10.016, 10.020, 10.024, 10.015,
    ]
    usl = 10.05
    plan = calculate_variable(
        lot_size=500, aql=0.01, limiting_quality=0.1, alpha=0.05, beta=0.1,
    )
    k = plan["acceptability_constant"]
    assert abs(plan["sample_size"] - 20) <= 2
    assert k == pytest.approx(1.72, abs=0.06)
    mean = statistics.mean(readings)
    s = statistics.stdev(readings)
    assert mean == pytest.approx(10.0197, abs=1e-3)
    assert (usl - mean) / s >= k
    assert (usl - 10.040) / s < k


def test_attribute_inspection_boundaries() -> None:
    assert evaluate_attribute(sample_size=20, acceptance_number=1, nonconforming=1)["passed"]
    assert not evaluate_attribute(sample_size=20, acceptance_number=1, nonconforming=2)["passed"]
    with pytest.raises(ValueError, match="Nonconforming"):
        evaluate_attribute(sample_size=20, acceptance_number=1, nonconforming=21)


def test_variable_inspection_limits_and_invalid_readings() -> None:
    values = [9.9, 10.0, 10.1]
    upper = evaluate_variable(
        sample_size=3, acceptability_constant=1.5, measurements=values,
        limit=10.2, direction="upper",
    )
    assert upper["passed"]
    assert upper["quality_index"] == pytest.approx(2)
    assert evaluate_variable(
        sample_size=3, acceptability_constant=1.5, measurements=values,
        limit=9.8, direction="lower",
    )["passed"]
    assert not evaluate_variable(
        sample_size=3, acceptability_constant=1.5, measurements=values,
        limit=9.9, direction="lower",
    )["passed"]
    with pytest.raises(ValueError, match="Exactly"):
        evaluate_variable(sample_size=2, acceptability_constant=1, measurements=values, limit=11, direction="upper")
    with pytest.raises(ValueError, match="nonzero"):
        evaluate_variable(sample_size=2, acceptability_constant=1, measurements=[1, 1], limit=2, direction="upper")
    with pytest.raises(ValueError, match="finite"):
        evaluate_variable(sample_size=2, acceptability_constant=1, measurements=[1, float("nan")], limit=2, direction="upper")


def test_two_sided_variable_estimates_and_boundaries() -> None:
    delta = 0.72 * math.sqrt(29 / 30)
    measurements = [100.15 - delta] * 15 + [100.15 + delta] * 15
    design = calculate_variable(
        lot_size=800, sample_size=30, lower_limit=98, upper_limit=102,
        max_nonconforming=0.0304, aql=0.01,
    )
    assert design["sample_size"] == 30 and design["limits"] == "two-sided"
    result = evaluate_two_sided_variable(
        sample_size=30, measurements=measurements, lower_limit=98, upper_limit=102,
        max_nonconforming=0.0304,
    )
    assert result["passed"]
    assert result["mean"] == pytest.approx(100.15)
    assert result["standard_deviation"] == pytest.approx(0.72)
    assert result["upper_quality_index"] == pytest.approx(1.85 / 0.72)
    assert result["lower_quality_index"] == pytest.approx(2.15 / 0.72)
    assert result["upper_nonconforming"] == pytest.approx(0.0032809543266395086)
    assert result["lower_nonconforming"] == pytest.approx(0.0005853465205735103)
    total = result["total_nonconforming"]
    assert evaluate_two_sided_variable(
        sample_size=30, measurements=measurements, lower_limit=98, upper_limit=102,
        max_nonconforming=total,
    )["passed"]
    assert not evaluate_two_sided_variable(
        sample_size=30, measurements=measurements, lower_limit=98, upper_limit=102,
        max_nonconforming=math.nextafter(total, 0),
    )["passed"]
    for lower, upper in ((99.9, 102), (98, 100.4)):
        assert not evaluate_two_sided_variable(
            sample_size=30, measurements=measurements, lower_limit=lower, upper_limit=upper,
            max_nonconforming=0.0304,
        )["passed"]
    for bad_values in (measurements[:-1], [1.0] * 30, [float("nan")] * 30):
        with pytest.raises(ValueError):
            evaluate_two_sided_variable(
                sample_size=30, measurements=bad_values, lower_limit=98, upper_limit=102,
                max_nonconforming=0.0304,
            )
    with pytest.raises(ValueError, match="exceeds"):
        calculate_variable(lot_size=29, sample_size=30, lower_limit=98, upper_limit=102, max_nonconforming=0.0304)


def test_two_sided_plan_configuration_validation() -> None:
    body = {
        "name": "Fill", "characteristic": "Weight", "plugin_id": "sampling-z19",
        "limit_direction": "both", "parameters": {
            "aql": 0.01, "sample_size": 30, "lower_limit": 98,
            "upper_limit": 102, "max_nonconforming": 0.0304,
        },
    }
    parameters = sampling_routes.PlanInput.model_validate(body).parameters
    assert isinstance(parameters, sampling_routes.TwoSidedParameters) and parameters.sample_size == 30
    for changes in (
        {"lower_limit": 102}, {"upper_limit": 97}, {"sample_size": 2},
        {"sample_size": 30.5}, {"max_nonconforming": 1.01}, {"lower_limit": float("nan")},
        {"alpha": 0.05},
    ):
        with pytest.raises(ValidationError):
            sampling_routes.PlanInput.model_validate({**body, "parameters": {**body["parameters"], **changes}})
    for changes in ({"plugin_id": "sampling-z14"}, {"limit_direction": "lower"}, {"specification_limit": 10}):
        with pytest.raises(ValidationError):
            sampling_routes.PlanInput.model_validate({**body, **changes})


def test_one_sided_manual_estimate_and_validation() -> None:
    params = {"method": "manual-m", "aql": 0.015, "sample_size": 15, "max_nonconforming": 0.0489}
    body = {
        "name": "Purity", "characteristic": "Purity", "plugin_id": "sampling-z19",
        "limit_direction": "lower", "specification_limit": 95, "parameters": params,
    }
    assert isinstance(sampling_routes.PlanInput.model_validate(body).parameters, sampling_routes.OneSidedMParameters)
    result = evaluate_one_sided_m_statistics(
        sample_size=15, mean=95.8, standard_deviation=0.65, limit=95, direction="lower", max_nonconforming=0.0489,
    )
    assert result["quality_index"] == pytest.approx(0.8 / 0.65)
    assert result["estimated_nonconforming"] == pytest.approx(0.10715511, abs=1e-8)
    assert not result["passed"]
    threshold = result["estimated_nonconforming"]
    assert evaluate_one_sided_m_statistics(
        sample_size=15, mean=95.8, standard_deviation=0.65, limit=95, direction="lower", max_nonconforming=threshold,
    )["passed"]
    assert not evaluate_one_sided_m_statistics(
        sample_size=15, mean=95.8, standard_deviation=0.65, limit=95, direction="lower",
        max_nonconforming=math.nextafter(threshold, 0),
    )["passed"]
    upper = evaluate_one_sided_m_statistics(
        sample_size=15, mean=95.8, standard_deviation=0.65, limit=96.6, direction="upper", max_nonconforming=0.2,
    )
    assert upper["passed"] and upper["estimated_nonconforming"] == pytest.approx(threshold)
    for index, passed in ((1.6029394224 - 1e-8, False), (1.6029394224 + 1e-8, True)):
        assert evaluate_one_sided_m_statistics(
            sample_size=15, mean=index, standard_deviation=1, limit=0, direction="lower", max_nonconforming=0.0489,
        )["passed"] is passed
    assert calculate_variable(lot_size=160, **params)["method"] == "manual-m"
    with pytest.raises(ValueError, match="exceeds"):
        calculate_variable(lot_size=14, **params)
    for changes in ({"sample_size": 2}, {"sample_size": 15.5}, {"max_nonconforming": 1.1}, {"alpha": 0.05}):
        with pytest.raises(ValidationError):
            sampling_routes.PlanInput.model_validate({**body, "parameters": {**params, **changes}})
    for changes in ({"limit_direction": "both"}, {"plugin_id": "sampling-z14"}, {"specification_limit": None}):
        with pytest.raises(ValidationError):
            sampling_routes.PlanInput.model_validate({**body, **changes})


@pytest.mark.asyncio
async def test_variable_test_api_matches_inspection_evaluation(monkeypatch: pytest.MonkeyPatch) -> None:
    from mes.config import settings

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(sampling_routes.router)
    app.dependency_overrides[get_current_user] = lambda: User(username="inspector")
    monkeypatch.setattr(settings, "AUTH_MODE", "none")
    monkeypatch.setattr(sampling_routes, "_adapter", lambda _plugin: calculate_variable)
    two = {
        "limit_direction": "both", "parameters": {
            "aql": 0.01, "sample_size": 30, "lower_limit": 98,
            "upper_limit": 102, "max_nonconforming": 0.0304,
        }, "mean": 100.15, "standard_deviation": 0.72,
    }
    one = {
        "limit_direction": "upper", "specification_limit": 10.2,
        "parameters": {"aql": 0.01, "limiting_quality": 0.1, "alpha": 0.05, "beta": 0.1},
        "lot_quantity": 1000, "sampling_unit_size": 2,
    }
    design = calculate_variable(lot_size=500, **one["parameters"])
    readings = [9.9 + (i % 3) * 0.1 for i in range(design["sample_size"])]
    one.update(mean=statistics.mean(readings), standard_deviation=statistics.stdev(readings))
    expected_one = evaluate_variable(
        sample_size=design["sample_size"], acceptability_constant=design["acceptability_constant"],
        measurements=readings, limit=10.2, direction="upper",
    )
    delta = 0.72 * math.sqrt(29 / 30)
    expected_two = evaluate_two_sided_variable(
        sample_size=30, measurements=[100.15 - delta] * 15 + [100.15 + delta] * 15,
        lower_limit=98, upper_limit=102, max_nonconforming=0.0304,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for request, expected in ((one, expected_one), (two, expected_two)):
            response = await client.post("/api/v1/sampling-plans/test-variable", json=request)
            assert response.status_code == 200
            data = response.json()["data"]
            assert data["passed"] == expected["passed"]
            if request is one:
                assert data["lot_size"] == 500 and data["sample_size"] == design["sample_size"]
            for key, value in expected.items():
                if key != "passed":
                    assert data[key] == pytest.approx(value)
        assert data["total_nonconforming"] == pytest.approx(0.003866300847213019)
        failed = await client.post("/api/v1/sampling-plans/test-variable", json={**two, "mean": 101.9})
        assert failed.status_code == 200 and not failed.json()["data"]["passed"]
        failed_one = await client.post("/api/v1/sampling-plans/test-variable", json={**one, "mean": 11})
        assert failed_one.status_code == 200 and not failed_one.json()["data"]["passed"]
        lower = {**one, "limit_direction": "lower", "specification_limit": 9.8}
        lower_response = await client.post("/api/v1/sampling-plans/test-variable", json=lower)
        expected_lower = evaluate_variable(
            sample_size=design["sample_size"], acceptability_constant=design["acceptability_constant"],
            measurements=readings, limit=9.8, direction="lower",
        )
        assert lower_response.status_code == 200
        assert lower_response.json()["data"]["passed"] == expected_lower["passed"]
        assert lower_response.json()["data"]["quality_index"] == pytest.approx(expected_lower["quality_index"])
        for changes in (
            {"standard_deviation": 0},
            {"parameters": {**two["parameters"], "lower_limit": 102}},
            {"lot_quantity": 800},
        ):
            assert (await client.post("/api/v1/sampling-plans/test-variable", json={**two, **changes})).status_code == 422
        with pytest.raises(ValidationError):
            sampling_routes.VariableTestInput.model_validate({**two, "mean": float("nan")})
        assert (await client.post("/api/v1/sampling-plans/test-variable", json={**one, "sampling_unit_size": 0})).status_code == 422
        assert (await client.post("/api/v1/sampling-plans/test-variable", json={**one, "lot_quantity": 2})).status_code == 422
        manual = {
            "limit_direction": "lower", "specification_limit": 95,
            "parameters": {"method": "manual-m", "aql": 0.015, "sample_size": 15, "max_nonconforming": 0.0489},
            "mean": 95.8, "standard_deviation": 0.65,
        }
        response = await client.post("/api/v1/sampling-plans/test-variable", json=manual)
        assert response.status_code == 200
        result = response.json()["data"]
        expected = evaluate_one_sided_m_variable(
            sample_size=15, measurements=[95.15] * 7 + [95.8] + [96.45] * 7,
            limit=95, direction="lower", max_nonconforming=0.0489,
        )
        assert not result["passed"] and result["method"] == "manual-m"
        assert result["estimated_nonconforming"] == pytest.approx(expected["estimated_nonconforming"])
        assert result["producer_risk"] == pytest.approx(0.0685683306)
        upper_manual = {**manual, "limit_direction": "upper"}
        response = await client.post("/api/v1/sampling-plans/test-variable", json=upper_manual)
        assert response.status_code == 200 and response.json()["data"]["producer_risk"] == pytest.approx(result["producer_risk"])
        no_aql = {**manual, "parameters": {k: v for k, v in manual["parameters"].items() if k != "aql"}}
        response = await client.post("/api/v1/sampling-plans/test-variable", json=no_aql)
        assert response.status_code == 200 and "producer_risk" not in response.json()["data"]
        for maximum, expected_risk in ((0, 0.9767304648), (1, 0.0)):
            body = {**manual, "parameters": {**manual["parameters"], "max_nonconforming": maximum}}
            response = await client.post("/api/v1/sampling-plans/test-variable", json=body)
            assert response.status_code == 200
            assert response.json()["data"]["producer_risk"] == pytest.approx(expected_risk, abs=1e-8)
        assert (await client.post("/api/v1/sampling-plans/test-variable", json={**manual, "lot_quantity": 4000})).status_code == 422


def test_zero_acceptance_finite_lot_and_impossible_plan() -> None:
    result = calculate_zero_acceptance(lot_size=100, limiting_quality=0.1, beta=0.1)
    n = result["sample_size"]
    assert n > 10
    assert result["acceptance_number"] == 0
    assert result["rejection_number"] == 1
    assert hypergeom.cdf(0, 100, 10, n) <= 0.1
    assert hypergeom.cdf(0, 100, 10, n - 1) > 0.1
    with pytest.raises(ValueError, match="No feasible"):
        calculate_zero_acceptance(lot_size=5, limiting_quality=0.01, beta=0.1)


def test_zero_acceptance_large_lot_matches_log_formula() -> None:
    result = calculate_zero_acceptance(lot_size=100000, limiting_quality=0.1, beta=0.1)
    assert result["sample_size"] == math.ceil(math.log(0.1) / math.log(0.9))
    assert result["distribution"] == "binomial"
    with pytest.raises(ValueError, match="maximum sample size"):
        calculate_zero_acceptance(lot_size=100000, limiting_quality=0.000001, beta=0.1)


def test_sampling_migration_upgrade_and_downgrade() -> None:
    path = Path(__file__).parents[2] / "alembic" / "versions" / "20261201_0002_sampling_plans.py"
    spec = importlib.util.spec_from_file_location("sampling_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("CREATE TABLE material_definitions (id CHAR(32) PRIMARY KEY)"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                inspector = sa.inspect(connection)
                assert "sampling_plans" in inspector.get_table_names()
                assert "sampling_plan_materials" in inspector.get_table_names()
                migration.downgrade()
                assert "sampling_plans" not in sa.inspect(connection).get_table_names()
    finally:
        engine.dispose()


def test_inspection_configuration_migration() -> None:
    path = Path(__file__).parents[2] / "alembic" / "versions" / "20261202_0001_sampling_inspection_config.py"
    spec = importlib.util.spec_from_file_location("inspection_config_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("CREATE TABLE material_definitions (id CHAR(32) PRIMARY KEY)"))
            connection.execute(sa.text("CREATE TABLE sampling_plans (id CHAR(32) PRIMARY KEY)"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                assert "sampling_unit_size" in {c["name"] for c in sa.inspect(connection).get_columns("material_definitions")}
                assert {"limit_direction", "specification_limit"} <= {
                    c["name"] for c in sa.inspect(connection).get_columns("sampling_plans")
                }
                migration.downgrade()
                assert "sampling_unit_size" not in {c["name"] for c in sa.inspect(connection).get_columns("material_definitions")}
    finally:
        engine.dispose()


def test_plan_sampling_unit_migration() -> None:
    path = Path(__file__).parents[2] / "alembic" / "versions" / "20261202_0002_plan_sampling_unit.py"
    spec = importlib.util.spec_from_file_location("plan_sampling_unit_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("CREATE TABLE sampling_plans (id CHAR(32) PRIMARY KEY)"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                assert "sampling_unit_size" in {c["name"] for c in sa.inspect(connection).get_columns("sampling_plans")}
                migration.downgrade()
                assert "sampling_unit_size" not in {c["name"] for c in sa.inspect(connection).get_columns("sampling_plans")}
    finally:
        engine.dispose()


def test_inspection_log_migration() -> None:
    path = Path(__file__).parents[2] / "alembic" / "versions" / "20261203_0001_sampling_inspections.py"
    spec = importlib.util.spec_from_file_location("inspection_log_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("CREATE TABLE material_lots (id CHAR(32) PRIMARY KEY)"))
            connection.execute(sa.text("CREATE TABLE sampling_plans (id CHAR(32) PRIMARY KEY)"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                assert {"inputs", "result", "design", "supplier_name"} <= {
                    column["name"] for column in sa.inspect(connection).get_columns("sampling_inspections")
                }
                migration.downgrade()
                assert "sampling_inspections" not in sa.inspect(connection).get_table_names()
    finally:
        engine.dispose()


def test_supplier_report_migration_backfills_existing_records() -> None:
    path = Path(__file__).parents[2] / "alembic" / "versions" / "20261203_0002_supplier_quality_report.py"
    spec = importlib.util.spec_from_file_location("supplier_report_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("CREATE TABLE material_lots (id CHAR(32) PRIMARY KEY, supplier_id CHAR(32))"))
            connection.execute(sa.text("CREATE TABLE inventory_transactions (material_lot_id CHAR(32), transaction_type TEXT)"))
            connection.execute(sa.text("CREATE TABLE sampling_inspections (lot_id CHAR(32))"))
            connection.execute(sa.text("INSERT INTO material_lots VALUES ('lot-a', 'supplier-a'), ('lot-b', 'supplier-a')"))
            connection.execute(sa.text("INSERT INTO inventory_transactions VALUES ('lot-a', 'receive')"))
            connection.execute(sa.text("INSERT INTO sampling_inspections VALUES ('lot-a'), ('lot-b')"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                rows = connection.execute(sa.text(
                    "SELECT lot_id, supplier_id, lot_received FROM sampling_inspections ORDER BY lot_id",
                )).all()
                assert rows == [("lot-a", "supplier-a", 1), ("lot-b", "supplier-a", 0)]
                migration.downgrade()
                assert "supplier_id" not in {c["name"] for c in sa.inspect(connection).get_columns("sampling_inspections")}
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_supplier_report_counts_and_later_receipts() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [
        UnitOfMeasure.__table__, MaterialDefinition.__table__, Supplier.__table__, material_suppliers,
        MaterialLot.__table__, SamplingPlan.__table__, sampling_plan_materials,
        StorageLocation.__table__, InventoryBalance.__table__, InventoryTransaction.__table__,
        SamplingInspection.__table__, SamplingCycle.__table__, SamplingCycleResult.__table__,
    ]
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with factory() as session:
            uom = UnitOfMeasure(symbol="EA", name="Each", uom_type="count")
            supplier = Supplier(name="Original", source_system="local", external_id="SUP")
            other_supplier = Supplier(name="Other", source_system="local", external_id="OTHER")
            session.add_all([uom, supplier, other_supplier])
            await session.flush()
            material = MaterialDefinition(code="MAT", name="Material", uom_id=uom.id)
            session.add(material)
            await session.flush()
            a = MaterialLot(material_id=material.id, lot_number="A", quantity_on_hand=0, supplier_id=supplier.id)
            b = MaterialLot(material_id=material.id, lot_number="B", quantity_on_hand=0, supplier_id=supplier.id)
            uninspected = MaterialLot(material_id=material.id, lot_number="C", quantity_on_hand=0, supplier_id=supplier.id)
            plan = SamplingPlan(name="Plan", characteristic="Seal", plugin_id="sampling-z14", parameters={})
            location = StorageLocation(name="Receiving", code="REC")
            session.add_all([a, b, uninspected, plan, location])
            await session.flush()
            stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
            for lot, passed, plugin in [(b, False, "sampling-z19"), (a, False, "sampling-z14"), (a, True, "sampling-z14")]:
                session.add(SamplingInspection(
                    lot_id=lot.id, plan_id=plan.id, supplier_id=supplier.id, lot_received=False,
                    lot_number=lot.lot_number, supplier_name="Original", material_name="Material",
                    plan_name="Plan", characteristic="Seal", severity="Major", inspector="operator",
                    passed=passed, plan_parameters={}, design={"plan": {"plugin_id": plugin}, "sample_size": 18},
                    inputs={}, result={"passed": passed}, created_at=stamp,
                ))
            await session.commit()
            before = (await sampling_routes.supplier_quality_report(supplier.id, session, None))["data"]
            assert (before["lots_received"], before["lots_inspected"]) == (0, 2)
            assert [(r["lot_number"], r["sampling_plan_type"], r["units_inspected"]) for r in before["failures"]] == [
                ("A", "Z1.4", 18), ("B", "Z1.9", 18),
            ]
            await InventoryTransactionService.receive(session, material_lot_id=a.id, to_location_id=location.id, quantity=1)
            await InventoryTransactionService.receive(session, material_lot_id=uninspected.id, to_location_id=location.id, quantity=1)
            await session.commit()
            supplier.name = "Renamed"
            a.supplier_id = other_supplier.id
            await session.commit()
            after = (await sampling_routes.supplier_quality_report(supplier.id, session, None))["data"]
            assert (after["lots_received"], after["lots_inspected"]) == (1, 2)
            assert after["supplier"]["name"] == "Renamed"
            assert all(item["supplier_name"] == "Original" for item in after["failures"])
            b.supplier_id = other_supplier.id
            await session.commit()
            await InventoryTransactionService.receive(session, material_lot_id=b.id, to_location_id=location.id, quantity=1)
            await session.commit()
            assert (await sampling_routes.supplier_quality_report(supplier.id, session, None))["data"]["lots_received"] == 1
            b.supplier_id = supplier.id
            await session.commit()
            await InventoryTransactionService.receive(session, material_lot_id=b.id, to_location_id=location.id, quantity=1)
            await session.commit()
            assert (await sampling_routes.supplier_quality_report(supplier.id, session, None))["data"]["lots_received"] == 2
    finally:
        await engine.dispose()


def test_variable_plan_meets_both_risks() -> None:
    result = calculate_variable(
        lot_size=1000, aql=0.01, limiting_quality=0.1, alpha=0.05, beta=0.1,
    )
    n = result["sample_size"]
    threshold = result["acceptability_constant"] * n**0.5
    assert nct.sf(threshold, n - 1, n**0.5 * norm.isf(0.01)) == pytest.approx(0.95)
    assert nct.sf(threshold, n - 1, n**0.5 * norm.isf(0.1)) <= 0.1
    with pytest.raises(InfeasibleSamplingPlan, match="No feasible"):
        calculate_variable(lot_size=2, aql=0.01, limiting_quality=0.1, alpha=0.05, beta=0.1)


def test_plan_input_rejects_bad_risks() -> None:
    with pytest.raises(ValidationError):
        sampling_routes.PlanInput(
            name="test", characteristic="appearance", plugin_id="sampling-z14",
            parameters={"aql": 0.2, "limiting_quality": 0.1, "alpha": 0.05, "beta": 0.1},
        )


@pytest.mark.asyncio
async def test_shared_plan_crud(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [
        UnitOfMeasure.__table__, MaterialDefinition.__table__, Supplier.__table__,
        material_suppliers, SamplingPlan.__table__, sampling_plan_materials,
    ]
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            uom = UnitOfMeasure(symbol="EA", name="Each", uom_type="count")
            session.add(uom)
            await session.flush()
            materials = [
                MaterialDefinition(code="A", name="A", uom_id=uom.id),
                MaterialDefinition(code="B", name="B", uom_id=uom.id),
            ]
            session.add_all(materials)
            await session.commit()
            other_uom = UnitOfMeasure(symbol="kg", name="Kilogram", uom_type="mass")
            session.add(other_uom)
            await session.flush()
            other_material = MaterialDefinition(code="C", name="C", uom_id=other_uom.id)
            session.add(other_material)
            await session.commit()
            with pytest.raises(ValidationException, match="same unit of measure"):
                await sampling_routes._materials(session, [materials[0].id, other_material.id])
            monkeypatch.setattr(sampling_routes, "_adapter", lambda _id: calculate_zero_acceptance)
            body = sampling_routes.PlanInput(
                name="Critical", characteristic="Seal", plugin_id="sampling-squeglia",
                parameters={"limiting_quality": 0.1, "beta": 0.1},
                material_ids=[m.id for m in materials],
            )
            created = await sampling_routes.create_plan(body, session, None)
            plan_id = created["data"]["id"]
            assert set(created["data"]["material_ids"]) == {m.id for m in materials}
            with pytest.raises(ValidationException, match="same unit of measure"):
                await MaterialService.update_material(session, materials[0].id, uom_id=other_uom.id)
            calculated = await sampling_routes.calculate_plan(
                plan_id, sampling_routes.CalculationInput(lot_size=1000), session, None,
            )
            assert calculated["data"]["acceptance_number"] == 0
            body.material_ids = [materials[1].id]
            updated = await sampling_routes.update_plan(plan_id, body, session, None)
            assert updated["data"]["material_ids"] == [materials[1].id]
            body.material_ids = [uuid4()]
            with pytest.raises(ValidationException):
                await sampling_routes.update_plan(plan_id, body, session, None)
            await sampling_routes.delete_plan(plan_id, session, None)
            assert (await sampling_routes.list_plans(session, None))["data"] == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_sampling_plugins_require_running_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    import mes.main
    from mes.config import settings

    manager = PluginManager()
    monkeypatch.setattr(mes.main, "plugin_manager", manager)
    monkeypatch.setattr(settings, "PLUGIN_DIR", str(Path(__file__).parents[2] / "plugins" / "system"))
    monkeypatch.setattr(settings, "PLUGIN_USER_DIR", str(tmp_path))
    ids = ("sampling-z14", "sampling-z19", "sampling-squeglia")
    discovered = await manager.discover_all()
    assert all(plugin_id in discovered for plugin_id in ids)
    for plugin_id in ids:
        with pytest.raises(ValidationException, match="not enabled"):
            sampling_routes._adapter(plugin_id)
        await manager.enable_plugin(plugin_id)
        assert callable(sampling_routes._adapter(plugin_id))
        await manager.disable_plugin(plugin_id)
        with pytest.raises(ValidationException, match="not enabled"):
            sampling_routes._adapter(plugin_id)


@pytest.mark.asyncio
async def test_sampling_api_persists_shared_assignments(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    import mes.main
    from mes.config import settings

    manager = PluginManager()
    monkeypatch.setattr(mes.main, "plugin_manager", manager)
    monkeypatch.setattr(settings, "PLUGIN_DIR", str(Path(__file__).parents[2] / "plugins" / "system"))
    monkeypatch.setattr(settings, "PLUGIN_USER_DIR", str(tmp_path))
    await manager.discover_all()
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [
        UnitOfMeasure.__table__, MaterialDefinition.__table__, Supplier.__table__,
        material_suppliers, SamplingPlan.__table__, sampling_plan_materials,
    ]
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(sampling_routes.router)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def session_override():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = session_override
    app.dependency_overrides[get_current_user] = lambda: None
    monkeypatch.setattr(settings, "AUTH_MODE", "none")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with factory() as session:
            uom = UnitOfMeasure(symbol="EA", name="Each", uom_type="count")
            session.add(uom)
            await session.flush()
            material = MaterialDefinition(code="API", name="API", uom_id=uom.id)
            session.add(material)
            await session.commit()
            material_id = str(material.id)
        body = {
            "name": "Seal", "characteristic": "Visual",
            "plugin_id": "sampling-squeglia",
            "parameters": {"limiting_quality": 0.1, "beta": 0.1},
            "material_ids": [material_id],
        }
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post("/api/v1/sampling-plans", json=body)).status_code == 422
            await manager.enable_plugin("sampling-squeglia")
            created = await client.post("/api/v1/sampling-plans", json=body)
            assert created.status_code == 201
            plan_id = created.json()["data"]["id"]
            listed = await client.get("/api/v1/sampling-plans")
            assert listed.json()["data"][0]["material_ids"] == [material_id]
            calculation = await client.post(
                f"/api/v1/sampling-plans/{plan_id}/calculate", json={"lot_size": 1000},
            )
            assert calculation.json()["data"]["acceptance_number"] == 0
            await manager.disable_plugin("sampling-squeglia")
            assert (await client.post(
                f"/api/v1/sampling-plans/{plan_id}/calculate", json={"lot_size": 1000},
            )).status_code == 422
            assert (await client.get("/api/v1/sampling-plans")).json()["data"][0]["id"] == plan_id
    finally:
        await manager.stop_all()
        await engine.dispose()


@pytest.mark.asyncio
async def test_two_sided_plan_cycle_and_inspection(monkeypatch: pytest.MonkeyPatch) -> None:
    from mes.config import settings

    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [
        UnitOfMeasure.__table__, MaterialDefinition.__table__, Supplier.__table__,
        material_suppliers, MaterialLot.__table__, SamplingPlan.__table__, sampling_plan_materials,
        SamplingInspection.__table__, InventoryTransaction.__table__, MaterialLotQualityEvent.__table__,
        SamplingCycle.__table__, SamplingCycleResult.__table__,
    ]
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(sampling_routes.router)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def session_override():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = session_override
    app.dependency_overrides[get_current_user] = lambda: User(username="inspector")
    monkeypatch.setattr(settings, "AUTH_MODE", "none")
    monkeypatch.setattr(sampling_routes, "_adapter", lambda _plugin: calculate_variable)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with factory() as session:
            unit = UnitOfMeasure(symbol="EA", name="Each", uom_type="count")
            session.add(unit)
            await session.flush()
            material = MaterialDefinition(code="BOTTLE", name="Bottles", uom_id=unit.id)
            session.add(material)
            await session.flush()
            lot = MaterialLot(material_id=material.id, lot_number="BIG", quantity_on_hand=800)
            small_lot = MaterialLot(material_id=material.id, lot_number="SMALL", quantity_on_hand=20)
            session.add_all([lot, small_lot])
            await session.commit()
            material_id, lot_id, small_id = map(str, (material.id, lot.id, small_lot.id))
        body = {
            "name": "Fill", "characteristic": "Weight", "plugin_id": "sampling-z19",
            "material_ids": [material_id], "sampling_unit_size": 1, "limit_direction": "both",
            "parameters": {
                "aql": 0.01, "sample_size": 30, "lower_limit": 98,
                "upper_limit": 102, "max_nonconforming": 0.0304,
            },
        }
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await client.post("/api/v1/sampling-plans", json=body)
            assert created.status_code == 201
            plan = created.json()["data"]
            assert plan["parameters"] == body["parameters"]
            path = f"/api/v1/sampling-plans/{plan['id']}"
            design = (await client.post(f"{path}/calculate", json={"lot_size": 800})).json()["data"]
            assert design["sample_size"] == 30 and design["upper_limit"] == 102

            small = await client.post(f"/api/v1/sampling-plans/cycles/{small_id}/start", json={})
            assert small.status_code == 200 and small.json()["data"]["cycle"]["state"] == "pending"
            assert small.json()["data"]["cycle"]["results"] == []
            assert (await client.post(f"{path}/inspection-preview", json={"lot_id": small_id})).status_code == 422

            assert (await client.post(f"/api/v1/sampling-plans/cycles/{lot_id}/start", json={})).status_code == 200
            preview = await client.post(f"{path}/inspection-preview", json={"lot_id": lot_id})
            assert preview.status_code == 200
            design = preview.json()["data"]
            updated = {**body, "parameters": {**body["parameters"], "upper_limit": 101}}
            assert (await client.put(path, json=updated)).status_code == 200
            frozen = (await client.post(f"{path}/inspection-preview", json={"lot_id": lot_id})).json()["data"]
            assert frozen["upper_limit"] == 102 and frozen["design_token"] == design["design_token"]
            readings = [99.44] * 15 + [100.86] * 15
            result = await client.post(f"{path}/inspect", json={
                "lot_id": lot_id, "design_token": design["design_token"], "measurements": readings,
            })
            assert result.status_code == 200 and result.json()["data"]["passed"] is True
            assert result.json()["data"]["total_nonconforming"] < 0.0304
            cycle = (await client.get(f"/api/v1/sampling-plans/cycles/{lot_id}")).json()["data"]["cycle"]
            assert cycle["state"] == "passed"
            assert cycle["results"][0]["plan_parameters"]["upper_limit"] == 102
            assert cycle["results"][0]["result"]["upper_quality_index"] > 2
            assert (await client.post(f"/api/v1/sampling-plans/cycles/{lot_id}/start", json={"retest": True})).status_code == 200
            retest = (await client.post(f"{path}/inspection-preview", json={"lot_id": lot_id})).json()["data"]
            assert retest["upper_limit"] == 101 and retest["design_token"] != design["design_token"]
            failed = await client.post(f"{path}/inspect", json={
                "lot_id": lot_id, "design_token": retest["design_token"], "measurements": readings,
            })
            assert failed.status_code == 200 and failed.json()["data"]["passed"] is False
            state = (await client.get(f"/api/v1/sampling-plans/cycles/{lot_id}")).json()["data"]
            assert state["cycle"]["state"] == "failed" and state["quarantined"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_manual_one_sided_plan_cycle_and_inspection(monkeypatch: pytest.MonkeyPatch) -> None:
    from mes.config import settings

    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [
        UnitOfMeasure.__table__, MaterialDefinition.__table__, Supplier.__table__,
        material_suppliers, MaterialLot.__table__, SamplingPlan.__table__, sampling_plan_materials,
        SamplingInspection.__table__, InventoryTransaction.__table__, MaterialLotQualityEvent.__table__,
        SamplingCycle.__table__, SamplingCycleResult.__table__,
    ]
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(sampling_routes.router)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def session_override():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = session_override
    app.dependency_overrides[get_current_user] = lambda: User(username="inspector")
    monkeypatch.setattr(settings, "AUTH_MODE", "none")
    monkeypatch.setattr(sampling_routes, "_adapter", lambda _plugin: calculate_variable)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with factory() as session:
            unit = UnitOfMeasure(symbol="kg", name="Kilogram", uom_type="mass")
            session.add(unit)
            await session.flush()
            material = MaterialDefinition(code="RESIN", name="Resin", uom_id=unit.id)
            session.add(material)
            await session.flush()
            lot = MaterialLot(material_id=material.id, lot_number="BIG", quantity_on_hand=4000)
            small = MaterialLot(material_id=material.id, lot_number="SMALL", quantity_on_hand=350)
            session.add_all([lot, small])
            await session.commit()
            material_id, lot_id, small_id = map(str, (material.id, lot.id, small.id))
        body = {
            "name": "Purity", "characteristic": "Purity", "plugin_id": "sampling-z19",
            "material_ids": [material_id], "sampling_unit_size": 25, "limit_direction": "lower",
            "specification_limit": 95,
            "parameters": {"method": "manual-m", "aql": 0.015, "sample_size": 15, "max_nonconforming": 0.0489},
        }
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await client.post("/api/v1/sampling-plans", json=body)
            assert created.status_code == 201
            assert created.json()["data"]["parameters"] == body["parameters"]
            path = f"/api/v1/sampling-plans/{created.json()['data']['id']}"
            design = await client.post(f"{path}/calculate", json={"lot_size": 160})
            assert design.status_code == 200 and design.json()["data"]["method"] == "manual-m"
            assert (await client.post(f"/api/v1/sampling-plans/cycles/{small_id}/start", json={})).status_code == 200
            assert (await client.post(f"{path}/inspection-preview", json={"lot_id": small_id})).status_code == 422
            assert (await client.post(f"/api/v1/sampling-plans/cycles/{lot_id}/start", json={})).status_code == 200
            preview = await client.post(f"{path}/inspection-preview", json={"lot_id": lot_id})
            assert preview.status_code == 200
            data = preview.json()["data"]
            assert data["lot_size"] == 160 and data["sample_size"] == 15
            result = await client.post(f"{path}/inspect", json={
                "lot_id": lot_id, "design_token": data["design_token"],
                "measurements": [95.15] * 7 + [95.8] + [96.45] * 7,
            })
            assert result.status_code == 200 and not result.json()["data"]["passed"]
            assert result.json()["data"]["estimated_nonconforming"] == pytest.approx(0.10715511, abs=1e-8)
            state = (await client.get(f"/api/v1/sampling-plans/cycles/{lot_id}")).json()["data"]
            assert state["cycle"]["state"] == "failed" and state["quarantined"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_lot_inspection_api_checks_plan_configuration_and_stale_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mes.config import settings

    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [
        UnitOfMeasure.__table__, MaterialDefinition.__table__, Supplier.__table__,
        material_suppliers, MaterialLot.__table__, SamplingPlan.__table__, sampling_plan_materials,
        SamplingInspection.__table__, InventoryTransaction.__table__, MaterialLotQualityEvent.__table__,
        SamplingCycle.__table__, SamplingCycleResult.__table__,
    ]
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(sampling_routes.router)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def session_override():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = session_override
    app.dependency_overrides[get_current_user] = lambda: User(username="inspector")
    monkeypatch.setattr(settings, "AUTH_MODE", "none")
    monkeypatch.setattr(
        sampling_routes, "_adapter",
        lambda plugin: (
            (lambda **_: {"sample_size": 3, "acceptability_constant": 1.5})
            if plugin == "sampling-z19" else
            (lambda **_: {"sample_size": 3, "acceptance_number": 1, "rejection_number": 2})
        ),
    )
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with factory() as session:
            uom = UnitOfMeasure(symbol="kg", name="Kilogram", uom_type="mass")
            session.add(uom)
            await session.flush()
            material = MaterialDefinition(code="BULK", name="Bulk", uom_id=uom.id)
            other = MaterialDefinition(code="OTHER", name="Other", uom_id=uom.id)
            session.add_all([material, other])
            await session.flush()
            supplier = Supplier(name="Supplier A")
            lot = MaterialLot(
                material_id=material.id, lot_number="QA-LOT", quantity_on_hand=7.5,
                supplier="Old supplier name", supplier_rel=supplier,
            )
            unrelated = MaterialLot(material_id=other.id, lot_number="OTHER-LOT", quantity_on_hand=10)
            attribute = SamplingPlan(
                name="Appearance", characteristic="Seal", severity="Major", plugin_id="sampling-z14",
                parameters={"aql": 0.01, "limiting_quality": 0.1, "alpha": 0.05, "beta": 0.1},
                materials=[material], sampling_unit_size=2,
            )
            variable = SamplingPlan(
                name="Thickness", characteristic="Thickness", plugin_id="sampling-z19",
                parameters={"aql": 0.01, "limiting_quality": 0.1, "alpha": 0.05, "beta": 0.1},
                limit_direction="upper", specification_limit=10.2, materials=[material], sampling_unit_size=1,
            )
            session.add_all([lot, unrelated, attribute, variable])
            await session.commit()
            lot_id, unrelated_id, attribute_id, variable_id = map(
                str, (lot.id, unrelated.id, attribute.id, variable.id),
            )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            path = f"/api/v1/sampling-plans/{attribute_id}"
            assert (await client.post(f"/api/v1/sampling-plans/cycles/{lot_id}/start", json={})).status_code == 200
            preview = await client.post(f"{path}/inspection-preview", json={"lot_id": lot_id})
            assert preview.status_code == 200
            design = preview.json()["data"]
            assert design["lot_size"] == 3
            assert (await client.post(f"{path}/inspection-preview", json={"lot_id": unrelated_id})).status_code == 422
            body = {"lot_id": lot_id, "design_token": design["design_token"], "nonconforming": 1}
            result = await client.post(f"{path}/inspect", json=body)
            assert result.status_code == 200 and result.json()["data"]["passed"] is True
            assert (await client.post(f"/api/v1/sampling-plans/cycles/{lot_id}/start", json={"retest": True})).status_code == 200
            body["design_token"] = (await client.post(f"{path}/inspection-preview", json={"lot_id": lot_id})).json()["data"]["design_token"]
            body["nonconforming"] = 2
            result = await client.post(f"{path}/inspect", json=body)
            assert result.status_code == 200 and result.json()["data"]["passed"] is False
            async with factory() as session:
                quarantined = await session.get(MaterialLot, UUID(lot_id))
                assert quarantined is not None
                assert quarantined.status == "quarantine"
                events = (await material_lot_quality_history(UUID(lot_id), None, 10, session, None))["data"]
                assert len(events) == 1
                assert events[0]["comment"] == "Quarantined due to failure of IQA test Appearance"
                assert events[0]["actor"] == "inspector"
                assert events[0]["inspection_id"] is not None
            body["nonconforming"] = 4
            assert (await client.post(f"{path}/inspect", json=body)).status_code == 422

            async with factory() as session:
                session.add(InventoryTransaction(
                    transaction_type="receive", material_lot_id=lot.id,
                    receipt_supplier_id=supplier.id, quantity=1, performed_at=datetime.now(timezone.utc),
                ))
                await session.commit()
            var_path = f"/api/v1/sampling-plans/{variable_id}"
            var_design = (await client.post(f"{var_path}/inspection-preview", json={"lot_id": lot_id})).json()["data"]
            assert var_design["lot_size"] == 7
            var_body = {"lot_id": lot_id, "design_token": var_design["design_token"], "measurements": [9.9, 10.0, 10.1]}
            result = await client.post(f"{var_path}/inspect", json=var_body)
            assert result.status_code == 200 and result.json()["data"]["passed"] is True
            var_body["measurements"] = [9.9, 10.0]
            assert (await client.post(f"{var_path}/inspect", json=var_body)).status_code == 422

            first = (await client.get("/api/v1/sampling-plans/inspections?limit=2")).json()
            assert len(first["data"]) == 2 and first["meta"]["pagination"]["has_more"]
            second = (await client.get(
                "/api/v1/sampling-plans/inspections",
                params={"limit": 2, "cursor": first["meta"]["pagination"]["cursor"]},
            )).json()
            records = first["data"] + second["data"]
            assert len(records) == 3 and not second["meta"]["pagination"]["has_more"]
            assert len({record["id"] for record in records}) == 3
            variable_record = next(record for record in records if record["plan_name"] == "Thickness")
            assert variable_record["inputs"]["measurements"] == [9.9, 10.0, 10.1]
            assert variable_record["result"]["quality_index"] == pytest.approx(2)
            assert variable_record["inspector"] == "inspector"
            assert variable_record["supplier_id"] == str(supplier.id) and variable_record["lot_received"]
            attribute_record = next(record for record in records if record["plan_name"] == "Appearance")
            assert (attribute_record["lot_number"], attribute_record["supplier_name"], attribute_record["material_name"]) == ("QA-LOT", "Supplier A", "Bulk")
            assert (attribute_record["characteristic"], attribute_record["severity"]) == ("Seal", "Major")
            assert attribute_record["inspected_at"].endswith("+00:00")
            assert (await client.get("/api/v1/sampling-plans/inspections", params={"cursor": str(uuid4())})).status_code == 422
            report = await client.get(f"/api/v1/sampling-plans/supplier-report/{supplier.id}")
            assert report.status_code == 200
            assert (report.json()["data"]["lots_received"], report.json()["data"]["lots_inspected"]) == (1, 1)
            assert report.json()["data"]["failures"][0]["sampling_plan_type"] == "Z1.4"

            async with factory() as session:
                updated_lot = await session.get(MaterialLot, lot.id)
                assert updated_lot is not None
                updated_lot.quantity_on_hand = 9
                await session.commit()
            body["nonconforming"] = 0
            assert (await client.post(f"{path}/inspect", json=body)).status_code == 422

            async with factory() as session:
                updated_plan = await session.get(SamplingPlan, attribute.id)
                updated_material = await session.get(MaterialDefinition, material.id)
                updated_supplier = await session.get(Supplier, supplier.id)
                assert updated_plan is not None and updated_material is not None and updated_supplier is not None
                updated_plan.sampling_unit_size = None
                updated_plan.name = "Renamed"
                updated_material.name = "Renamed material"
                updated_supplier.name = "Renamed supplier"
                await session.commit()
            history = (await client.get("/api/v1/sampling-plans/inspections")).json()["data"]
            assert sum(record["plan_name"] == "Appearance" for record in history) == 2
            assert all(record["material_name"] == "Bulk" and record["supplier_name"] == "Supplier A" for record in history)
            assert (await client.post(f"/api/v1/sampling-plans/cycles/{lot_id}/start", json={"retest": True})).status_code == 200
            missing = await client.post(f"{path}/inspection-preview", json={"lot_id": lot_id})
            assert missing.status_code == 422
            assert "sampling plan" in missing.json()["error"]["message"]
            async with factory() as session:
                updated_plan = await session.get(SamplingPlan, attribute.id)
                updated_material = await session.get(MaterialDefinition, other.id)
                assert updated_plan is not None and updated_material is not None
                new_uom = UnitOfMeasure(symbol="lb", name="Pound", uom_type="mass")
                session.add(new_uom)
                await session.flush()
                updated_material.uom_id = new_uom.id
                updated_plan.sampling_unit_size = 2
                updated_plan.materials.append(updated_material)
                await session.commit()
            assert (await client.post(f"/api/v1/sampling-plans/cycles/{lot_id}/start", json={"retest": True})).status_code == 200
            mixed = await client.post(f"{path}/inspection-preview", json={"lot_id": lot_id})
            assert mixed.status_code == 422
            assert "same unit of measure" in mixed.json()["error"]["message"]
    finally:
        await engine.dispose()
