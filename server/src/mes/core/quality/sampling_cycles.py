"""Persist receipt and re-test inspection-cycle snapshots."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import logging
from math import isfinite
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy import true as sql_true
from starlette.concurrency import run_in_threadpool
from pydantic import ValidationError

from mes.core.inventory.models import InventoryTransaction
from mes.core.material.models import MaterialLot, MaterialLotQualityEvent
from mes.core.material.service import MaterialLotService
from mes.framework.api.exceptions import ValidationException

from .sampling_calculations import InfeasibleSamplingPlan, sampling_unit_count
from .sampling_models import SamplingCycle, SamplingCycleResult, SamplingInspection, SamplingPlan, sampling_plan_materials

logger = logging.getLogger("mes.quality")


async def current_cycle(session: AsyncSession, lot_id: UUID) -> SamplingCycle | None:
    result = await session.execute(select(SamplingCycle).where(
        SamplingCycle.lot_id == lot_id,
        SamplingCycle.is_current == sql_true(),
        SamplingCycle.is_active == sql_true(),
    ))
    return result.scalar_one_or_none()


async def has_quality_hold(session: AsyncSession, lot: MaterialLot) -> bool:
    cycle = await current_cycle(session, lot.id)
    if cycle is not None:
        return cycle.state in ("pending", "failed")
    return bool(await session.scalar(select(select(SamplingPlan.id).join(
        sampling_plan_materials, sampling_plan_materials.c.sampling_plan_id == SamplingPlan.id,
    ).where(
        sampling_plan_materials.c.material_id == lot.material_id,
        SamplingPlan.is_active == sql_true(),
    ).exists())))


async def start_cycle(
    session: AsyncSession,
    lot: MaterialLot,
    *,
    purpose: Literal["initial", "retest"],
    actor: str,
) -> SamplingCycle | None:
    """Create a new cycle while the caller holds the lot's database row lock."""
    if not isfinite(lot.quantity_on_hand) or lot.quantity_on_hand < 0:
        raise ValidationException(message="The lot quantity must be finite and nonnegative")
    if not actor.strip():
        raise ValidationException(message="An inspection cycle actor is required")
    result = await session.execute(
        select(SamplingPlan).join(
            sampling_plan_materials, sampling_plan_materials.c.sampling_plan_id == SamplingPlan.id,
        ).options(selectinload(SamplingPlan.materials)).where(
            sampling_plan_materials.c.material_id == lot.material_id,
            SamplingPlan.is_active == sql_true(),
        ).order_by(SamplingPlan.name, SamplingPlan.id),
    )
    plans = list(result.scalars().all())
    if not plans:
        if purpose == "retest":
            raise ValidationException(message="The material has no sampling plans to re-test")
        old = await current_cycle(session, lot.id)
        if old is not None:
            old.is_current = False
        return None
    snapshots = [{
        "id": str(plan.id),
        "name": plan.name,
        "description": plan.description,
        "characteristic": plan.characteristic,
        "severity": plan.severity,
        "plugin_id": plan.plugin_id,
        "parameters": deepcopy(plan.parameters),
        "sampling_unit_size": plan.sampling_unit_size,
        "limit_direction": plan.limit_direction,
        "specification_limit": plan.specification_limit,
        "uom_consistent": len({material.uom_id for material in plan.materials if material.is_active}) <= 1,
    } for plan in plans]
    old = await current_cycle(session, lot.id)
    if old is not None:
        old.is_current = False
    cycle = SamplingCycle(
        lot_id=lot.id,
        quantity=lot.quantity_on_hand,
        plans=snapshots,
        purpose=purpose,
        state="pending",
        is_current=True,
        started_by=actor,
    )
    session.add(cycle)
    await session.flush()
    return cycle


async def cycle_design(cycle: SamplingCycle, plan_id: UUID) -> tuple[dict[str, Any], dict[str, Any]]:
    plan = next((item for item in cycle.plans if item["id"] == str(plan_id)), None)
    if plan is None:
        raise ValidationException(message="The plan is not assigned to this inspection cycle")
    if not plan["uom_consistent"]:
        raise ValidationException(message="All materials assigned to a sampling plan must use the same unit of measure")
    unit_size = plan["sampling_unit_size"]
    if unit_size is None or not isfinite(unit_size) or unit_size <= 0:
        raise ValidationException(message="Configure a sampling unit size on this sampling plan before starting a new cycle")
    try:
        lot_size = sampling_unit_count(cycle.quantity, unit_size)
    except ValueError as exc:
        raise ValidationException(message=str(exc)) from exc
    if plan["plugin_id"] == "sampling-z19" and plan["limit_direction"] != "both" and (
        plan["limit_direction"] is None or plan["specification_limit"] is None
    ):
        raise ValidationException(message="Configure the variable plan's specification limit before starting a new cycle")
    from .sampling_routes import OneSidedMParameters, Parameters, TwoSidedParameters, _adapter, validate_variable_configuration

    try:
        parameters = (
            TwoSidedParameters.model_validate(plan["parameters"])
            if plan["plugin_id"] == "sampling-z19" and plan["limit_direction"] == "both"
            else OneSidedMParameters.model_validate(plan["parameters"])
            if plan["plugin_id"] == "sampling-z19" and plan["parameters"].get("method") == "manual-m"
            else Parameters.model_validate(plan["parameters"])
        )
    except ValidationError as exc:
        raise ValidationException(message="The sampling plan has invalid parameters") from exc
    if plan["plugin_id"] == "sampling-z19":
        try:
            validate_variable_configuration(parameters, plan["limit_direction"], plan["specification_limit"])
        except ValueError as exc:
            raise ValidationException(message=str(exc)) from exc
    elif plan["plugin_id"] == "sampling-squeglia":
        assert isinstance(parameters, Parameters)
        if parameters.aql is not None or parameters.alpha is not None:
            raise ValidationException(message="Zero-acceptance plans require only limiting quality and beta")
    elif (
        isinstance(parameters, Parameters) and (
        parameters.aql is None or parameters.alpha is None
        or parameters.aql >= parameters.limiting_quality
        )
    ):
        raise ValidationException(message="The sampling plan requires valid AQL and alpha values")

    try:
        result = await run_in_threadpool(_adapter(plan["plugin_id"]), lot_size=lot_size, **plan["parameters"])
    except InfeasibleSamplingPlan as exc:
        result = {"infeasible": True, "infeasible_reason": str(exc), "sample_size": 0}
    except ValueError as exc:
        raise ValidationException(message=str(exc)) from exc
    design = {
        **result,
        "lot_size": lot_size,
        "lot_quantity": cycle.quantity,
        "sampling_unit_size": unit_size,
        "plan": {key: plan[key] for key in (
            "name", "description", "characteristic", "severity", "plugin_id",
            "limit_direction", "specification_limit",
        )},
    }
    token_data = {"cycle_id": str(cycle.id), "plan": plan, "design": design}
    design["design_token"] = hashlib.sha256(
        json.dumps(token_data, sort_keys=True, allow_nan=False).encode("utf-8"),
    ).hexdigest()
    return plan, design


async def record_cycle_inspection(
    session: AsyncSession,
    lot: MaterialLot,
    cycle: SamplingCycle,
    plan: dict[str, Any],
    design: dict[str, Any],
    result: dict[str, Any],
    inputs: dict[str, Any],
    actor: str,
) -> SamplingInspection:
    plan_id = UUID(plan["id"])
    if cycle.lot_id != lot.id or not cycle.is_current or cycle.state not in ("pending", "failed"):
        raise ValidationException(message="The inspection cycle is no longer active")
    if lot.status == "quarantine" and cycle.purpose != "retest":
        raise ValidationException(message="Start a re-test to inspect a quarantined lot")
    if cycle.quantity != lot.quantity_on_hand:
        raise ValidationException(message="The lot quantity changed; start a new inspection cycle")
    if plan not in cycle.plans:
        raise ValidationException(message="The plan is not assigned to this inspection cycle")
    existing = await session.scalar(select(SamplingCycleResult.id).where(
        SamplingCycleResult.cycle_id == cycle.id, SamplingCycleResult.plan_id == plan_id,
    ))
    if existing is not None:
        raise ValidationException(message="This plan has already been inspected in the current cycle")
    lot_received = False
    if lot.supplier_id is not None:
        lot_received = bool(await session.scalar(select(select(InventoryTransaction.id).where(
            InventoryTransaction.material_lot_id == lot.id,
            InventoryTransaction.transaction_type == "receive",
            InventoryTransaction.receipt_supplier_id == lot.supplier_id,
        ).exists())))
    inspection = SamplingInspection(
        lot_id=lot.id, plan_id=plan_id, supplier_id=lot.supplier_id, lot_received=lot_received,
        lot_number=lot.lot_number, supplier_name=lot.supplier_rel.name if lot.supplier_rel else lot.supplier,
        material_name=lot.material.name, plan_name=plan["name"], characteristic=plan["characteristic"],
        severity=plan["severity"], inspector=actor, passed=result["passed"],
        plan_parameters=plan["parameters"], design=design, inputs=inputs, result=result,
    )
    session.add(inspection)
    await session.flush()
    session.add(SamplingCycleResult(cycle_id=cycle.id, plan_id=plan_id, inspection_id=inspection.id))
    await session.flush()
    if not result["passed"]:
        cycle.state = "failed"
        await MaterialLotService.quarantine(
            session, lot.id, source="automatic", actor=actor, inspection_id=inspection.id, plan_name=plan["name"],
        )
    results = (await session.execute(
        select(SamplingInspection.passed).join(
            SamplingCycleResult, SamplingCycleResult.inspection_id == SamplingInspection.id,
        ).where(SamplingCycleResult.cycle_id == cycle.id),
    )).scalars().all()
    if len(results) == len(cycle.plans) and all(results):
        cycle.state = "passed"
        if cycle.purpose == "retest" and lot.status == "quarantine":
            quarantine = await session.scalar(select(MaterialLotQualityEvent).where(
                MaterialLotQualityEvent.lot_id == lot.id,
                MaterialLotQualityEvent.action == "quarantine",
            ).order_by(MaterialLotQualityEvent.created_at.desc(), MaterialLotQualityEvent.id.desc()).limit(1))
            if quarantine is None:
                logger.warning("Cannot automatically release lot %s: quarantine audit event is missing", lot.id)
            elif quarantine.source == "automatic":
                sources = (await session.execute(select(MaterialLotQualityEvent.source).where(
                    MaterialLotQualityEvent.lot_id == lot.id,
                    MaterialLotQualityEvent.action == "quarantine",
                    MaterialLotQualityEvent.created_at == quarantine.created_at,
                ))).scalars().all()
                if all(source == "automatic" for source in sources):
                    await MaterialLotService.release_quarantine(
                        session, lot.id, actor=actor, source="automatic",
                    )
                else:
                    logger.warning("Cannot automatically release lot %s: quarantine origin is ambiguous", lot.id)
    return inspection


async def record_infeasible_plans(
    session: AsyncSession, lot: MaterialLot, cycle: SamplingCycle, actor: str,
) -> None:
    for snapshot in cycle.plans:
        existing = await session.scalar(select(SamplingCycleResult.id).where(
            SamplingCycleResult.cycle_id == cycle.id,
            SamplingCycleResult.plan_id == UUID(snapshot["id"]),
        ))
        if existing is not None:
            continue
        try:
            plan, design = await cycle_design(cycle, UUID(snapshot["id"]))
        except ValidationException as exc:
            logger.warning("Cannot calculate cycle %s plan %s: %s", cycle.id, snapshot["name"], exc.message)
            continue
        if design.get("infeasible"):
            await record_cycle_inspection(
                session, lot, cycle, plan, design,
                {"passed": True, "automatic": True, "reason": "infeasible"}, {}, actor,
            )
