/**
 * Material Management API — thin wrappers around axios calls.
 */

import api from "./client";
import type {
  Material,
  MaterialCreate,
  MaterialUpdate,
  MaterialLot,
  MaterialLotCreate,
  MaterialLotUpdate,
  Supplier,
  SupplierCreate,
  SupplierUpdate,
  ApiResponse,
  ApiListResponse,
} from "../types";

// ─── Material Definitions ─────────────────────────────────────────────

export async function fetchMaterials(
  materialType?: string,
): Promise<ApiListResponse<Material>> {
  const params: Record<string, string> = { limit: "200" };
  if (materialType) params.material_type = materialType;
  const { data } = await api.get<ApiListResponse<Material>>("/materials", { params });
  return data;
}

export async function fetchAllMaterials(): Promise<Material[]> {
  const all: Material[] = [];
  let cursor: string | undefined;
  do {
    const response = await api.get<{
      data: Material[];
      meta: { pagination: { cursor: string | null; has_more: boolean } };
    }>("/materials", { params: { limit: 200, ...(cursor ? { cursor } : {}) } });
    all.push(...response.data.data);
    const pagination = response.data.meta.pagination;
    cursor = pagination?.has_more ? pagination.cursor ?? undefined : undefined;
    if (pagination?.has_more && !cursor) throw new Error("Missing material pagination cursor");
  } while (cursor);
  return all;
}

export async function fetchMaterial(id: string): Promise<Material> {
  const { data } = await api.get<ApiResponse<Material>>(`/materials/${id}`);
  return data.data;
}

export async function createMaterial(body: MaterialCreate): Promise<Material> {
  const { data } = await api.post<ApiResponse<Material>>("/materials", body);
  return data.data;
}

export async function updateMaterial(id: string, body: MaterialUpdate): Promise<Material> {
  const { data } = await api.patch<ApiResponse<Material>>(`/materials/${id}`, body);
  return data.data;
}

export async function deleteMaterial(id: string): Promise<void> {
  await api.delete(`/materials/${id}`);
}

// ─── Suppliers ────────────────────────────────────────────────────────

export interface SupplierMaterialDirectory {
  suppliers: Supplier[];
  materials: { id: string; name: string; code: string; supplier_ids: string[] }[];
}

export async function fetchSupplierMaterialDirectory(): Promise<SupplierMaterialDirectory> {
  const { data } = await api.get<ApiResponse<SupplierMaterialDirectory>>("/suppliers/material-directory");
  return data.data;
}

export interface SupplierQualityFailure {
  inspected_at: string;
  lot_number: string;
  supplier_name: string | null;
  plan_name: string;
  sampling_plan_type: string;
  material_name: string;
  characteristic: string;
  severity: string | null;
  units_inspected: number;
}

export interface SupplierQualityReport {
  supplier: Pick<Supplier, "id" | "name" | "description" | "source_system" | "external_id">;
  lots_received: number;
  lots_inspected: number;
  failures: SupplierQualityFailure[];
}

export async function fetchSupplierQualityReport(id: string): Promise<SupplierQualityReport> {
  const { data } = await api.get<ApiResponse<SupplierQualityReport>>(`/sampling-plans/supplier-report/${id}`);
  return data.data;
}

export async function fetchSuppliers(): Promise<ApiListResponse<Supplier>> {
  const { data } = await api.get<ApiListResponse<Supplier>>("/suppliers", {
    params: { limit: "200" },
  });
  return data;
}

export async function createSupplier(body: SupplierCreate): Promise<Supplier> {
  const { data } = await api.post<ApiResponse<Supplier>>("/suppliers", body);
  return data.data;
}

export async function importSupplier(body: SupplierCreate & {
  source_system: string;
  external_id: string;
}): Promise<Supplier> {
  const { data } = await api.post<ApiResponse<Supplier>>("/suppliers/import", body);
  return data.data;
}

export async function updateSupplier(
  id: string,
  body: SupplierUpdate,
): Promise<Supplier> {
  const { data } = await api.patch<ApiResponse<Supplier>>(
    `/suppliers/${id}`,
    body,
  );
  return data.data;
}

export async function deleteSupplier(id: string): Promise<void> {
  await api.delete(`/suppliers/${id}`);
}

// ─── Material Lots ────────────────────────────────────────────────────

export async function fetchMaterialLots(
  materialId?: string,
  status?: string,
): Promise<ApiListResponse<MaterialLot>> {
  const params: Record<string, string> = { limit: "200" };
  if (materialId) params.material_id = materialId;
  if (status) params.status = status;
  const { data } = await api.get<ApiListResponse<MaterialLot>>("/material-lots", {
    params,
  });
  return data;
}

export async function fetchMaterialLot(id: string): Promise<MaterialLot> {
  const { data } = await api.get<ApiResponse<MaterialLot>>(`/material-lots/${id}`);
  return data.data;
}

export async function createMaterialLot(body: MaterialLotCreate): Promise<MaterialLot> {
  const { data } = await api.post<ApiResponse<MaterialLot>>("/material-lots", body);
  return data.data;
}

export async function updateMaterialLot(
  id: string,
  body: MaterialLotUpdate,
): Promise<MaterialLot> {
  const { data } = await api.patch<ApiResponse<MaterialLot>>(
    `/material-lots/${id}`,
    body,
  );
  return data.data;
}
