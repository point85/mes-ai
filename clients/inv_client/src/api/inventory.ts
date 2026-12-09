/**
 * Inventory Management API — thin wrappers around axios calls.
 * Follows the wip_client pattern with unwrap helpers.
 */

import api from "./client";
import type {
  StorageLocation,
  StorageLocationCreate,
  StorageLocationUpdate,
  MaterialLot,
  MaterialLotCreate,
  MaterialLotUpdate,
  Material,
  Supplier,
  InventoryBalance,
  InventoryTransaction,
  ReceivePayload,
  PutawayPayload,
  PickPayload,
  TransferPayload,
  ConsumePayload,
  AdjustPayload,
  ShipPayload,
  InventoryBalanceQuery,
  InventoryTransactionQuery,
  StorageLocationQuery,
  TrackingMethod,
} from "../types";

// Unwrap { status, data } envelope
function unwrap<T>(res: { data: { data: T } }): T {
  return res.data.data;
}

function unwrapList<T>(res: { data: { data: T[] } }): T[] {
  return res.data.data;
}

// Shared error extraction helper
export function apiErrorMessage(err: unknown): string {
  return (
    (err as { response?: { data?: { error?: { message?: string } } } })?.response
      ?.data?.error?.message ?? "Request failed"
  );
}

// ── Storage Locations ────────────────────────────────────────────────

export const fetchStorageLocations = (params?: StorageLocationQuery) =>
  api
    .get("/storage-locations", { params: { limit: 200, ...params } })
    .then(unwrapList<StorageLocation>);

export const fetchStorageLocation = (id: string) =>
  api.get(`/storage-locations/${id}`).then(unwrap<StorageLocation>);

export const createStorageLocation = (body: StorageLocationCreate) =>
  api.post("/storage-locations", body).then(unwrap<StorageLocation>);

export const updateStorageLocation = (id: string, body: StorageLocationUpdate) =>
  api.patch(`/storage-locations/${id}`, body).then(unwrap<StorageLocation>);

export const deleteStorageLocation = (id: string) =>
  api.delete(`/storage-locations/${id}`);

// ── Material Lots ────────────────────────────────────────────────────

export const fetchMaterialLots = (params?: {
  material_id?: string;
  tracking_method?: TrackingMethod;
  status?: string;
  limit?: number;
}) =>
  api
    .get("/material-lots", { params: { limit: 200, ...params } })
    .then(unwrapList<MaterialLot>);

export const fetchMaterialLot = (id: string) =>
  api.get(`/material-lots/${id}`).then(unwrap<MaterialLot>);

export const fetchMaterialLotByNumber = (lotNumber: string) =>
  api.get(`/material-lots/by-number/${encodeURIComponent(lotNumber)}`).then(unwrap<MaterialLot>);

export const fetchMaterialLotBySerial = (serial: string) =>
  api.get(`/material-lots/by-serial/${encodeURIComponent(serial)}`).then(unwrap<MaterialLot>);

export const createMaterialLot = (body: MaterialLotCreate) =>
  api.post("/material-lots", body).then(unwrap<MaterialLot>);

export const updateMaterialLot = (id: string, body: MaterialLotUpdate) =>
  api.patch(`/material-lots/${id}`, body).then(unwrap<MaterialLot>);

export const deleteMaterialLot = (id: string) =>
  api.delete(`/material-lots/${id}`);

// ── Inventory Balances ───────────────────────────────────────────────

export const fetchInventoryBalances = (params?: InventoryBalanceQuery) =>
  api
    .get("/inventory/balances", { params: { limit: 200, ...params } })
    .then(unwrapList<InventoryBalance>);

export const fetchInventoryBalance = (id: string) =>
  api.get(`/inventory/balances/${id}`).then(unwrap<InventoryBalance>);

// ── Inventory Transactions ───────────────────────────────────────────

export const fetchInventoryTransactions = (params?: InventoryTransactionQuery) =>
  api
    .get("/inventory/transactions", { params: { limit: 200, ...params } })
    .then(unwrapList<InventoryTransaction>);

export const fetchInventoryTransaction = (id: string) =>
  api.get(`/inventory/transactions/${id}`).then(unwrap<InventoryTransaction>);

// ── Core Inventory Operations ────────────────────────────────────────

/**
 * Receive inventory into a location (typically receiving dock).
 * Creates an inventory balance if one doesn't exist.
 */
export const receiveInventory = (payload: ReceivePayload) =>
  api.post("/inventory/receive", payload).then(unwrap<InventoryTransaction>);

/**
 * Put-away inventory from a receiving/staging location to a storage location.
 */
export const putawayInventory = (payload: PutawayPayload) =>
  api.post("/inventory/putaway", payload).then(unwrap<InventoryTransaction>);

/**
 * Pick inventory from a storage location to a staging/shipping location.
 */
export const pickInventory = (payload: PickPayload) =>
  api.post("/inventory/pick", payload).then(unwrap<InventoryTransaction>);

/**
 * Transfer inventory between any two locations.
 * General-purpose move that can be used for any location-to-location transfer.
 */
export const transferInventory = (payload: TransferPayload) =>
  api.post("/inventory/transfer", payload).then(unwrap<InventoryTransaction>);

/**
 * Move inventory (alias for transfer, kept for compatibility).
 */
export const moveInventory = (payload: TransferPayload) =>
  api.post("/inventory/move", payload).then(unwrap<InventoryTransaction>);

/**
 * Consume inventory from a location (e.g., for production consumption).
 */
export const consumeInventory = (payload: ConsumePayload) =>
  api.post("/inventory/consume", payload).then(unwrap<InventoryTransaction>);

/**
 * Adjust inventory quantity at a location (cycle count, damage, etc.).
 */
export const adjustInventory = (payload: AdjustPayload) =>
  api.post("/inventory/adjust", payload).then(unwrap<InventoryTransaction>);

/**
 * Ship a finished item (WIP transferred off its route) out of inventory.
 */
export const shipInventory = (payload: ShipPayload) =>
  api.post("/inventory/ship", payload).then(unwrap<InventoryTransaction>);

// ── Materials (reference data) ───────────────────────────────────────

async function fetchAllReferenceData<T>(path: string): Promise<T[]> {
  const items: T[] = [];
  const seenCursors = new Set<string>();
  let cursor: string | undefined;
  do {
    const response = await api.get<{
      data: T[];
      meta: { pagination: { cursor: string | null; has_more: boolean } };
    }>(path, { params: { limit: 200, ...(cursor ? { cursor } : {}) } });
    items.push(...response.data.data);
    const pagination = response.data.meta.pagination;
    if (pagination.has_more && (!pagination.cursor || seenCursors.has(pagination.cursor))) {
      throw new Error(`Invalid pagination cursor for ${path}`);
    }
    cursor = pagination.has_more ? pagination.cursor ?? undefined : undefined;
    if (cursor) seenCursors.add(cursor);
  } while (cursor);
  return items;
}

export const fetchMaterials = () => fetchAllReferenceData<Material>("/materials");

export const fetchSuppliers = () => fetchAllReferenceData<Supplier>("/suppliers");

export interface SamplingPlan {
  id: string;
  name: string;
  description: string | null;
  characteristic: string;
  severity: string | null;
  plugin_id: "sampling-z14" | "sampling-z19" | "sampling-squeglia";
  material_ids: string[];
  limit_direction: "upper" | "lower" | "both" | null;
  specification_limit: number | null;
}

export interface InspectionDesign {
  sample_size: number;
  lot_size: number;
  lot_quantity: number;
  sampling_unit_size: number;
  design_token: string;
  plan: Pick<SamplingPlan, "name" | "description" | "characteristic" | "severity" | "plugin_id" | "limit_direction" | "specification_limit">;
  acceptance_number?: number;
  rejection_number?: number;
  acceptability_constant?: number;
  method?: "manual-m";
  lower_limit?: number;
  upper_limit?: number;
  max_nonconforming?: number;
  infeasible?: boolean;
  infeasible_reason?: string;
}

export interface InspectionResult extends InspectionDesign {
  passed: boolean;
  nonconforming?: number;
  mean?: number;
  standard_deviation?: number;
  quality_index?: number;
  lower_quality_index?: number;
  upper_quality_index?: number;
  lower_nonconforming?: number;
  upper_nonconforming?: number;
  total_nonconforming?: number;
}

export interface SamplingInspection {
  id: string;
  plan_id: string;
  inspected_at: string;
  lot_number: string;
  supplier_name: string | null;
  material_name: string;
  plan_name: string;
  characteristic: string;
  severity: string | null;
  inspector: string;
  passed: boolean;
  plan_parameters: Record<string, unknown>;
  design: Record<string, unknown>;
  inputs: Record<string, unknown>;
  result: Record<string, unknown>;
}

export interface MeasurementDraft {
  design_token: string;
  version: number;
  measurements: string[];
}

export interface InspectionCycleState {
  held: boolean;
  quarantined: boolean;
  cycle: null | {
    id: string;
    quantity: number;
    plans: Array<Omit<SamplingPlan, "material_ids">>;
    purpose: "initial" | "retest";
    state: "pending" | "failed" | "passed" | "overridden";
    results: SamplingInspection[];
    measurement_drafts: Record<string, MeasurementDraft>;
  };
}

export const fetchInspectionCycle = (lotId: string) =>
  api.get(`/sampling-plans/cycles/${lotId}`).then(unwrap<InspectionCycleState>);

export const startInspectionCycle = (lotId: string, retest: boolean, expectedCycleId?: string | null) =>
  api.post(`/sampling-plans/cycles/${lotId}/start`, {
    retest, ...(expectedCycleId !== undefined ? { expected_cycle_id: expectedCycleId } : {}),
  }).then(unwrap<InspectionCycleState>);

export async function fetchInspectionLog(cursor?: string): Promise<{
  data: SamplingInspection[];
  nextCursor: string | null;
}> {
  const response = await api.get("/sampling-plans/inspections", { params: { cursor } });
  return {
    data: response.data.data,
    nextCursor: response.data.meta.pagination.cursor,
  };
}

export const fetchSamplingPlans = () =>
  api.get("/sampling-plans").then(unwrapList<SamplingPlan>);

export const previewInspection = (planId: string, lotId: string) =>
  api.post(`/sampling-plans/${planId}/inspection-preview`, { lot_id: lotId }).then(unwrap<InspectionDesign>);

export const saveMeasurementDraft = (
  planId: string, lotId: string, cycleId: string, designToken: string, expectedVersion: number, measurements: string[],
) => api.put(`/sampling-plans/${planId}/measurement-draft`, {
  lot_id: lotId, cycle_id: cycleId, design_token: designToken, expected_version: expectedVersion, measurements,
}).then(unwrap<MeasurementDraft>);

export const executeInspection = (
  planId: string, lotId: string, designToken: string,
  inputs: { nonconforming: number } | { measurements: number[]; draft_version: number },
) => api.post(`/sampling-plans/${planId}/inspect`, { lot_id: lotId, design_token: designToken, ...inputs }).then(unwrap<InspectionResult>);