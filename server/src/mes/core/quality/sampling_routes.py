"""Configuration and calculation API for custom sampling plans."""

from __future__ import annotations

from datetime import timezone
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy import false as sql_false, true as sql_true
from starlette.concurrency import run_in_threadpool

from mes.core.material.models import MaterialDefinition, MaterialLot
from mes.core.material.service import MaterialLotService, SupplierService
from mes.framework.api.exceptions import ConflictException, NotFoundException, ValidationException
from mes.framework.api.responses import list_response, success_response
from mes.framework.auth.dependencies import require_permission
from mes.framework.auth.models import User
from mes.framework.db import get_db_session

from .sampling_models import SamplingCycleResult, SamplingInspection, SamplingPlan
from .sampling_cycles import current_cycle, cycle_design, has_quality_hold, record_cycle_inspection, record_infeasible_plans, start_cycle
from .sampling_calculations import (
    calculate_attribute_risks, evaluate_attribute, evaluate_one_sided_m_statistics, evaluate_one_sided_m_variable, evaluate_two_sided_statistics,
    evaluate_two_sided_variable, evaluate_variable, evaluate_variable_statistics, one_sided_m_producer_risk, sampling_unit_count,
)

router = APIRouter(prefix="/api/v1/sampling-plans", tags=["Sampling Plans"])


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    limiting_quality: float = Field(gt=0, lt=1)
    beta: float = Field(gt=0, lt=1)
    aql: float | None = Field(default=None, gt=0, lt=1)
    alpha: float | None = Field(default=None, gt=0, lt=1)


class TwoSidedParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    aql: float | None = Field(default=None, gt=0, lt=1)
    sample_size: int = Field(ge=3, le=10_000, strict=True)
    lower_limit: float
    upper_limit: float
    max_nonconforming: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def validate_limits(self) -> "TwoSidedParameters":
        if self.lower_limit >= self.upper_limit:
            raise ValueError("Lower specification limit must be less than upper specification limit")
        return self


class OneSidedMParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    method: Literal["manual-m"]
    aql: float | None = Field(default=None, gt=0, lt=1)
    sample_size: int = Field(ge=3, le=10_000, strict=True)
    max_nonconforming: float = Field(ge=0, le=1)


def validate_variable_configuration(
    parameters: Parameters | TwoSidedParameters | OneSidedMParameters,
    direction: Literal["upper", "lower", "both"] | None,
    specification_limit: float | None,
) -> None:
    if direction == "both":
        if not isinstance(parameters, TwoSidedParameters) or specification_limit is not None:
            raise ValueError("Two-sided variable plans require lower and upper limits, sample size, and maximum nonconforming")
    elif direction not in ("upper", "lower") or specification_limit is None:
        raise ValueError("Variable plans require a specification limit and direction")
    elif isinstance(parameters, OneSidedMParameters):
        return
    elif not isinstance(parameters, Parameters):
        raise ValueError("One-sided variable plans require risk or manual M parameters")
    elif parameters.aql is None or parameters.alpha is None or parameters.aql >= parameters.limiting_quality:
        raise ValueError("Variable plans require AQL and alpha, with AQL less than limiting quality")


class PlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    characteristic: str = Field(min_length=1, max_length=255)
    severity: Literal["Critical", "Major", "Minor"] | None = None
    plugin_id: Literal["sampling-z14", "sampling-z19", "sampling-squeglia"]
    parameters: Parameters | TwoSidedParameters | OneSidedMParameters
    material_ids: list[UUID] = Field(default_factory=list[UUID])
    sampling_unit_size: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    limit_direction: Literal["upper", "lower", "both"] | None = None
    specification_limit: float | None = Field(default=None, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_parameters(self) -> "PlanInput":
        p = self.parameters
        if self.plugin_id == "sampling-z19":
            validate_variable_configuration(p, self.limit_direction, self.specification_limit)
        elif not isinstance(p, Parameters):
            raise ValueError("Manual variable parameters require a variable plan")
        elif self.plugin_id == "sampling-squeglia":
            if p.aql is not None or p.alpha is not None:
                raise ValueError("Zero-acceptance plans require only limiting quality and beta")
        elif p.aql is None or p.alpha is None:
            raise ValueError("AQL and alpha are required")
        elif p.aql >= p.limiting_quality:
            raise ValueError("AQL must be less than limiting quality")
        if self.plugin_id != "sampling-z19" and (self.limit_direction is not None or self.specification_limit is not None):
            raise ValueError("Specification limits are only supported for variable plans")
        if not self.name.strip() or not self.characteristic.strip():
            raise ValueError("Name and characteristic must not be blank")
        return self


class CalculationInput(BaseModel):
    lot_size: int = Field(ge=1, le=9_007_199_254_740_991, strict=True)


class RiskTestInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    plugin_id: Literal["sampling-z14", "sampling-squeglia"]
    lot_quantity: float = Field(gt=0)
    sampling_unit_size: float = Field(gt=0)
    sample_size: int = Field(ge=1, le=10_000, strict=True)
    acceptance_number: int = Field(ge=0, strict=True)
    rejection_number: int = Field(ge=1, strict=True)
    limiting_quality: float = Field(gt=0, lt=1)
    aql: float | None = Field(default=None, gt=0, lt=1)

    @model_validator(mode="after")
    def validate_plan(self) -> "RiskTestInput":
        if self.acceptance_number >= self.sample_size or self.rejection_number != self.acceptance_number + 1:
            raise ValueError("Acceptance must be less than the sample size and rejection must equal acceptance plus one")
        if self.plugin_id == "sampling-squeglia":
            if self.acceptance_number != 0 or self.aql is not None:
                raise ValueError("Zero-acceptance plans require acceptance 0, rejection 1, and no AQL")
        elif self.aql is None or self.aql >= self.limiting_quality:
            raise ValueError("AQL must be positive and less than limiting quality")
        return self


class ZeroAcceptanceTestInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    lot_quantity: float = Field(gt=0)
    sampling_unit_size: float = Field(gt=0)
    limiting_quality: float = Field(gt=0, lt=1)
    beta: float = Field(gt=0, lt=1)


class VariableTestInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    limit_direction: Literal["upper", "lower", "both"]
    specification_limit: float | None = None
    parameters: Parameters | TwoSidedParameters | OneSidedMParameters
    mean: float
    standard_deviation: float = Field(gt=0)
    lot_quantity: float | None = Field(default=None, gt=0)
    sampling_unit_size: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_test(self) -> "VariableTestInput":
        validate_variable_configuration(self.parameters, self.limit_direction, self.specification_limit)
        if isinstance(self.parameters, Parameters) and (self.lot_quantity is None or self.sampling_unit_size is None):
            raise ValueError("Risk-based tests require lot quantity and sampling unit size")
        if not isinstance(self.parameters, Parameters) and (self.lot_quantity is not None or self.sampling_unit_size is not None):
            raise ValueError("Manually configured tests do not check lot size")
        return self


class InspectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    lot_id: UUID
    design_token: str = Field(min_length=64, max_length=64)
    nonconforming: int | None = Field(default=None, ge=0, strict=True)
    measurements: list[float] | None = Field(default=None, max_length=10_000)
    draft_version: int | None = Field(default=None, ge=0, strict=True)


class MeasurementDraftInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lot_id: UUID
    cycle_id: UUID
    design_token: str = Field(min_length=64, max_length=64)
    expected_version: int = Field(ge=0, strict=True)
    measurements: list[str] = Field(max_length=10_000)


class InspectionPreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lot_id: UUID


class CycleStartInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retest: bool = False
    expected_cycle_id: UUID | None = None


def _adapter(plugin_id: str) -> Any:
    from mes.main import plugin_manager

    info = plugin_manager.plugins.get(plugin_id)
    if info is None or not info.is_running or info.instance is None:
        raise ValidationException(message=f"Sampling plugin '{plugin_id}' is not enabled")
    return info.instance.get_adapter()


async def _get_plan(session: AsyncSession, plan_id: UUID) -> SamplingPlan:
    result = await session.execute(
        select(SamplingPlan).options(selectinload(SamplingPlan.materials)).where(
            SamplingPlan.id == plan_id, SamplingPlan.is_active == sql_true(),
        ),
    )
    plan = result.scalar_one_or_none()
    if plan is None:
        raise NotFoundException(resource="SamplingPlan", resource_id=str(plan_id))
    return plan


def _serialize(plan: SamplingPlan) -> dict[str, Any]:
    return {
        "id": plan.id,
        "name": plan.name,
        "description": plan.description,
        "characteristic": plan.characteristic,
        "severity": plan.severity,
        "plugin_id": plan.plugin_id,
        "parameters": plan.parameters,
        "sampling_unit_size": plan.sampling_unit_size,
        "limit_direction": plan.limit_direction,
        "specification_limit": plan.specification_limit,
        "material_ids": [material.id for material in plan.materials if material.is_active],
    }


async def _materials(session: AsyncSession, ids: list[UUID]) -> list[MaterialDefinition]:
    unique_ids = set(ids)
    if not unique_ids:
        return []
    result = await session.execute(select(MaterialDefinition).where(
        MaterialDefinition.id.in_(unique_ids), MaterialDefinition.is_active == sql_true(),
    ))
    materials = list(result.scalars().all())
    if len(materials) != len(unique_ids):
        raise ValidationException(message="One or more materials do not exist or are inactive")
    if len({material.uom_id for material in materials}) > 1:
        raise ValidationException(message="All materials assigned to a sampling plan must use the same unit of measure")
    return materials


@router.get("")
async def list_plans(
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
) -> dict[str, Any]:
    result = await session.execute(select(SamplingPlan).options(
        selectinload(SamplingPlan.materials),
    ).where(SamplingPlan.is_active == sql_true()).order_by(SamplingPlan.name))
    plans = [_serialize(plan) for plan in result.scalars().all()]
    return list_response(plans, limit=max(len(plans), 1))


def _serialize_inspection(inspection: SamplingInspection) -> dict[str, Any]:
    timestamp = inspection.created_at
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return {
        "id": inspection.id,
        "inspected_at": timestamp.isoformat(),
        "lot_id": inspection.lot_id,
        "plan_id": inspection.plan_id,
        "supplier_id": inspection.supplier_id,
        "lot_received": inspection.lot_received,
        "lot_number": inspection.lot_number,
        "supplier_name": inspection.supplier_name,
        "material_name": inspection.material_name,
        "plan_name": inspection.plan_name,
        "characteristic": inspection.characteristic,
        "severity": inspection.severity,
        "inspector": inspection.inspector,
        "passed": inspection.passed,
        "plan_parameters": inspection.plan_parameters,
        "design": inspection.design,
        "inputs": inspection.inputs,
        "result": inspection.result,
    }


@router.get("/inspections")
async def list_inspections(
    cursor: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
) -> dict[str, Any]:
    query = select(SamplingInspection)
    if cursor is not None:
        anchor = await session.get(SamplingInspection, cursor)
        if anchor is None:
            raise ValidationException(message="Invalid inspection log cursor")
        query = query.where(or_(
            SamplingInspection.created_at < anchor.created_at,
            and_(SamplingInspection.created_at == anchor.created_at, SamplingInspection.id < anchor.id),
        ))
    result = await session.execute(
        query.order_by(SamplingInspection.created_at.desc(), SamplingInspection.id.desc()).limit(limit + 1),
    )
    records = list(result.scalars().all())
    has_more = len(records) > limit
    records = records[:limit]
    return list_response(
        [_serialize_inspection(record) for record in records],
        cursor=str(records[-1].id) if has_more else None,
        limit=limit, has_more=has_more,
    )


@router.get("/supplier-report/{supplier_id}")
async def supplier_quality_report(
    supplier_id: UUID,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
) -> dict[str, Any]:
    supplier = await SupplierService.get_supplier(session, supplier_id)
    counts = (await session.execute(select(
        func.count(func.distinct(SamplingInspection.lot_id)),
        func.count(func.distinct(case(
            (SamplingInspection.lot_received == sql_true(), SamplingInspection.lot_id),
        ))),
    ).where(SamplingInspection.supplier_id == supplier_id))).one()
    result = await session.execute(select(
        SamplingInspection.created_at,
        SamplingInspection.lot_number,
        SamplingInspection.supplier_name,
        SamplingInspection.plan_name,
        SamplingInspection.material_name,
        SamplingInspection.characteristic,
        SamplingInspection.severity,
        SamplingInspection.design,
    ).where(
        SamplingInspection.supplier_id == supplier_id, SamplingInspection.passed == sql_false(),
    ).order_by(SamplingInspection.created_at, SamplingInspection.lot_number, SamplingInspection.id))
    failures = []
    for row in result:
        timestamp = row.created_at
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        plugin_id = row.design["plan"]["plugin_id"]
        failures.append({
            "inspected_at": timestamp.isoformat(),
            "lot_number": row.lot_number,
            "supplier_name": row.supplier_name,
            "plan_name": row.plan_name,
            "sampling_plan_type": {
                "sampling-z14": "Z1.4", "sampling-z19": "Z1.9", "sampling-squeglia": "Squeglia",
            }[plugin_id],
            "material_name": row.material_name,
            "characteristic": row.characteristic,
            "severity": row.severity,
            "units_inspected": row.design["sample_size"],
        })
    return success_response({
        "supplier": {
            "id": supplier.id, "name": supplier.name, "description": supplier.description,
            "source_system": supplier.source_system, "external_id": supplier.external_id,
        },
        "lots_received": counts[1], "lots_inspected": counts[0], "failures": failures,
    })


@router.post("", status_code=201)
async def create_plan(
    body: PlanInput,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.create")),
) -> dict[str, Any]:
    _adapter(body.plugin_id)
    materials = await _materials(session, body.material_ids)
    plan = SamplingPlan(
        **body.model_dump(exclude={"material_ids", "parameters"}),
        parameters=body.parameters.model_dump(exclude_none=True),
        materials=materials,
    )
    session.add(plan)
    await session.flush()
    await session.commit()
    return success_response(_serialize(plan))


@router.put("/{plan_id}")
async def update_plan(
    plan_id: UUID,
    body: PlanInput,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.update")),
) -> dict[str, Any]:
    plan = await _get_plan(session, plan_id)
    _adapter(body.plugin_id)
    materials = await _materials(session, body.material_ids)
    for key, value in body.model_dump(exclude={"material_ids", "parameters"}).items():
        setattr(plan, key, value)
    plan.parameters = body.parameters.model_dump(exclude_none=True)
    plan.materials = materials
    await session.commit()
    return success_response(_serialize(plan))


@router.delete("/{plan_id}", status_code=204)
async def delete_plan(
    plan_id: UUID,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.delete")),
) -> None:
    plan = await _get_plan(session, plan_id)
    plan.is_active = False
    await session.commit()


@router.post("/{plan_id}/calculate")
async def calculate_plan(
    plan_id: UUID,
    body: CalculationInput,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
) -> dict[str, Any]:
    plan = await _get_plan(session, plan_id)
    adapter = _adapter(plan.plugin_id)
    try:
        result = await run_in_threadpool(adapter, lot_size=body.lot_size, **plan.parameters)
    except ValueError as exc:
        raise ValidationException(message=str(exc)) from exc
    return success_response(result)


@router.post("/test")
async def test_plan_risks(
    body: RiskTestInput,
    _user: User = Depends(require_permission("material.read")),
) -> dict[str, Any]:
    try:
        lot_size = sampling_unit_count(body.lot_quantity, body.sampling_unit_size)
        if body.sample_size > lot_size:
            raise ValueError("Sample size cannot exceed the number of sampling units in the lot")
        risks = await run_in_threadpool(
            calculate_attribute_risks, lot_size=lot_size, sample_size=body.sample_size,
            acceptance_number=body.acceptance_number, limiting_quality=body.limiting_quality,
            aql=body.aql,
        )
    except ValueError as exc:
        raise ValidationException(message=str(exc)) from exc
    return success_response({"lot_size": lot_size, **risks})


@router.post("/test-zero-acceptance")
async def test_zero_acceptance_plan(
    body: ZeroAcceptanceTestInput,
    _user: User = Depends(require_permission("material.read")),
) -> dict[str, Any]:
    adapter = _adapter("sampling-squeglia")
    try:
        lot_size = sampling_unit_count(body.lot_quantity, body.sampling_unit_size)
        design = await run_in_threadpool(
            adapter, lot_size=lot_size, limiting_quality=body.limiting_quality, beta=body.beta,
        )
    except ValueError as exc:
        raise ValidationException(message=str(exc)) from exc
    return success_response({"lot_size": lot_size, **design})


@router.post("/test-variable")
async def test_variable_plan(
    body: VariableTestInput,
    _user: User = Depends(require_permission("material.read")),
) -> dict[str, Any]:
    adapter = _adapter("sampling-z19")
    try:
        if isinstance(body.parameters, TwoSidedParameters):
            p = body.parameters
            result = evaluate_two_sided_statistics(
                sample_size=p.sample_size, mean=body.mean, standard_deviation=body.standard_deviation,
                lower_limit=p.lower_limit, upper_limit=p.upper_limit, max_nonconforming=p.max_nonconforming,
            )
            design = {"sample_size": p.sample_size, "lower_limit": p.lower_limit, "upper_limit": p.upper_limit, "limits": "two-sided"}
        elif isinstance(body.parameters, OneSidedMParameters):
            p = body.parameters
            assert body.specification_limit is not None and body.limit_direction in ("upper", "lower")
            result = evaluate_one_sided_m_statistics(
                sample_size=p.sample_size, mean=body.mean, standard_deviation=body.standard_deviation,
                limit=body.specification_limit, direction=body.limit_direction, max_nonconforming=p.max_nonconforming,
            )
            design = {"sample_size": p.sample_size, "limits": "one-sided", "method": "manual-m"}
            if p.aql is not None:
                design["producer_risk"] = one_sided_m_producer_risk(
                    sample_size=p.sample_size, max_nonconforming=p.max_nonconforming, aql=p.aql,
                )
        else:
            assert body.lot_quantity is not None and body.sampling_unit_size is not None
            assert body.specification_limit is not None and body.limit_direction in ("upper", "lower")
            lot_size = sampling_unit_count(body.lot_quantity, body.sampling_unit_size)
            design = await run_in_threadpool(
                adapter, lot_size=lot_size, **body.parameters.model_dump(exclude_none=True),
            )
            result = evaluate_variable_statistics(
                mean=body.mean, standard_deviation=body.standard_deviation,
                limit=body.specification_limit, direction=body.limit_direction,
                acceptability_constant=design["acceptability_constant"],
            )
            design["lot_size"] = lot_size
    except ValueError as exc:
        raise ValidationException(message=str(exc)) from exc
    return success_response({**design, **result})


async def _cycle_response(session: AsyncSession, lot: MaterialLot) -> dict[str, Any]:
    cycle = await current_cycle(session, lot.id)
    held = await has_quality_hold(session, lot)
    if cycle is None:
        return {"held": held, "quarantined": lot.status == "quarantine", "cycle": None}
    inspections = (await session.execute(select(SamplingInspection).join(
        SamplingCycleResult, SamplingCycleResult.inspection_id == SamplingInspection.id,
    ).where(SamplingCycleResult.cycle_id == cycle.id))).scalars().all()
    return {
        "held": held,
        "quarantined": lot.status == "quarantine",
        "cycle": {
            "id": cycle.id, "quantity": cycle.quantity, "plans": cycle.plans,
            "purpose": cycle.purpose, "state": cycle.state,
            "results": [_serialize_inspection(item) for item in inspections],
            "measurement_drafts": cycle.measurement_drafts or {},
        },
    }


@router.get("/cycles/{lot_id}")
async def get_cycle(
    lot_id: UUID,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
) -> dict[str, Any]:
    lot = await MaterialLotService.get_lot(session, lot_id)
    return success_response(await _cycle_response(session, lot))


@router.post("/cycles/{lot_id}/start")
async def begin_cycle(
    lot_id: UUID,
    body: CycleStartInput,
    session: AsyncSession = Depends(get_db_session),
    user: User = Depends(require_permission("inventory.update")),
) -> dict[str, Any]:
    lot = await MaterialLotService.lock_lot(session, lot_id)
    if lot.status == "quarantine" and not body.retest:
        raise ValidationException(message="Start a re-test to inspect a quarantined lot")
    cycle = await current_cycle(session, lot.id)
    if "expected_cycle_id" in body.model_fields_set and (cycle.id if cycle else None) != body.expected_cycle_id:
        raise ValidationException(message="The inspection cycle changed; reopen QA to reload it")
    if body.retest or cycle is None:
        cycle = await start_cycle(session, lot, purpose="retest" if body.retest else "initial", actor=user.username)
        if cycle is not None:
            await record_infeasible_plans(session, lot, cycle, user.username)
    response = await _cycle_response(session, lot)
    await session.commit()
    return success_response(response)


async def _inspection_design(
    session: AsyncSession, plan_id: UUID, lot_id: UUID,
) -> tuple[dict[str, Any], dict[str, Any]]:
    cycle = await current_cycle(session, lot_id)
    if cycle is None:
        raise ValidationException(message="Start an inspection cycle before inspecting this lot")
    return await cycle_design(cycle, plan_id)


@router.post("/{plan_id}/inspection-preview")
async def preview_inspection(
    plan_id: UUID,
    body: InspectionPreviewInput,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("material.read")),
) -> dict[str, Any]:
    _, design = await _inspection_design(session, plan_id, body.lot_id)
    return success_response(design)


@router.put("/{plan_id}/measurement-draft")
async def save_measurement_draft(
    plan_id: UUID,
    body: MeasurementDraftInput,
    session: AsyncSession = Depends(get_db_session),
    _user: User = Depends(require_permission("inventory.update")),
) -> dict[str, Any]:
    lot = await MaterialLotService.lock_lot(session, body.lot_id)
    cycle = await current_cycle(session, lot.id)
    if cycle is None or cycle.id != body.cycle_id or cycle.state not in ("pending", "failed"):
        raise ValidationException(message="The inspection cycle changed; reopen QA to reload it")
    if lot.status == "quarantine" and cycle.purpose != "retest":
        raise ValidationException(message="Start a re-test to inspect a quarantined lot")
    if cycle.quantity != lot.quantity_on_hand:
        raise ValidationException(message="The lot quantity changed; start a new inspection cycle")
    plan, design = await cycle_design(cycle, plan_id)
    if plan["plugin_id"] != "sampling-z19" or design.get("infeasible"):
        raise ValidationException(message="Measurements can only be saved for an active variable plan")
    if body.design_token != design["design_token"]:
        raise ValidationException(message="The lot or plan changed; reload the sampling plan before saving")
    if len(body.measurements) != design["sample_size"]:
        raise ValidationException(message="The measurements do not match the sample size")
    existing_result = await session.scalar(select(SamplingCycleResult.id).where(
        SamplingCycleResult.cycle_id == cycle.id, SamplingCycleResult.plan_id == plan_id,
    ))
    if existing_result is not None:
        raise ValidationException(message="This plan has already been inspected in the current cycle")
    drafts = dict(cycle.measurement_drafts or {})
    existing = drafts.get(str(plan_id))
    version = existing["version"] if existing else 0
    if body.expected_version != version:
        raise ConflictException(message="Measurements were changed in another session; reopen QA to load them")
    draft = {"design_token": body.design_token, "version": version + 1, "measurements": body.measurements}
    drafts[str(plan_id)] = draft
    cycle.measurement_drafts = drafts
    await session.commit()
    return success_response(draft)


@router.post("/{plan_id}/inspect")
async def inspect_plan(
    plan_id: UUID,
    body: InspectionInput,
    session: AsyncSession = Depends(get_db_session),
    user: User = Depends(require_permission("inventory.update")),
) -> dict[str, Any]:
    lot = await MaterialLotService.lock_lot(session, body.lot_id)
    cycle = await current_cycle(session, lot.id)
    if cycle is None:
        raise ValidationException(message="Start an inspection cycle before inspecting this lot")
    plan, design = await _inspection_design(session, plan_id, body.lot_id)
    if body.design_token != design["design_token"]:
        raise ValidationException(message="The lot or plan changed; reload the sampling plan before inspection")
    if plan["plugin_id"] == "sampling-z19":
        draft = (cycle.measurement_drafts or {}).get(str(plan_id))
        version = draft["version"] if draft else 0
        if (body.draft_version is None and version != 0) or (
            body.draft_version is not None and body.draft_version != version
        ):
            raise ConflictException(message="Measurements were changed in another session; reopen QA to load them")
    try:
        if design.get("infeasible"):
            raise ValueError("This infeasible plan has already been automatically passed")
        if plan["plugin_id"] == "sampling-z19":
            if body.measurements is None or body.nonconforming is not None:
                raise ValueError("Provide measurements for the variable plan")
            if plan["limit_direction"] == "both":
                result = evaluate_two_sided_variable(
                    sample_size=design["sample_size"], measurements=body.measurements,
                    lower_limit=design["lower_limit"], upper_limit=design["upper_limit"],
                    max_nonconforming=design["max_nonconforming"],
                )
            elif design.get("method") == "manual-m":
                assert plan["specification_limit"] is not None and plan["limit_direction"] in ("upper", "lower")
                result = evaluate_one_sided_m_variable(
                    sample_size=design["sample_size"], measurements=body.measurements,
                    limit=plan["specification_limit"], direction=plan["limit_direction"],
                    max_nonconforming=design["max_nonconforming"],
                )
            else:
                assert plan["specification_limit"] is not None and plan["limit_direction"] is not None
                result = evaluate_variable(
                    sample_size=design["sample_size"],
                    acceptability_constant=design["acceptability_constant"],
                    measurements=body.measurements,
                    limit=plan["specification_limit"],
                    direction=plan["limit_direction"],
                )
        else:
            if body.nonconforming is None or body.measurements is not None:
                raise ValueError("Provide the nonconforming count for the attribute plan")
            result = evaluate_attribute(
                sample_size=design["sample_size"],
                acceptance_number=design["acceptance_number"],
                nonconforming=body.nonconforming,
            )
    except ValueError as exc:
        raise ValidationException(message=str(exc)) from exc
    await record_cycle_inspection(
        session, lot, cycle, plan, design, result,
        body.model_dump(exclude={"lot_id", "design_token", "draft_version"}, exclude_none=True), user.username,
    )
    if cycle.measurement_drafts and str(plan_id) in cycle.measurement_drafts:
        drafts = dict(cycle.measurement_drafts)
        del drafts[str(plan_id)]
        cycle.measurement_drafts = drafts or None
    await session.commit()
    return success_response({**design, **result})
