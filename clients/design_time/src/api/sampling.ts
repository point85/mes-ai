import api from "./client";
import type { ApiListResponse, ApiResponse } from "../types";

export interface SamplingPlan {
  id: string;
  name: string;
  description: string | null;
  characteristic: string;
  severity: string | null;
  plugin_id: string;
  parameters: Record<string, number | string>;
  material_ids: string[];
  sampling_unit_size: number | null;
  limit_direction: "upper" | "lower" | "both" | null;
  specification_limit: number | null;
}

export type SamplingPlanInput = Omit<SamplingPlan, "id">;

export async function fetchSamplingPlans(): Promise<SamplingPlan[]> {
  const { data } = await api.get<ApiListResponse<SamplingPlan>>("/sampling-plans");
  return data.data;
}

export async function createSamplingPlan(body: SamplingPlanInput): Promise<SamplingPlan> {
  const { data } = await api.post<ApiResponse<SamplingPlan>>("/sampling-plans", body);
  return data.data;
}

export async function updateSamplingPlan(id: string, body: SamplingPlanInput): Promise<SamplingPlan> {
  const { data } = await api.put<ApiResponse<SamplingPlan>>(`/sampling-plans/${id}`, body);
  return data.data;
}
