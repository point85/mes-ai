import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Dialog, DialogPanel, DialogTitle } from "@headlessui/react";
import { DocumentDuplicateIcon, PencilSquareIcon, PlusIcon, TrashIcon, XMarkIcon } from "@heroicons/react/24/outline";
import api from "../../api/client";
import { fetchAllMaterials } from "../../api/material";
import CloneDialog from "../../components/CloneDialog";
import { usePlugins } from "../../hooks/usePlugins";
import type { ApiListResponse } from "../../types";
import TestPlanDialog from "./TestPlanDialog";
import VariableTestDialog from "./VariableTestDialog";
import type { VariableTestConfiguration } from "./VariableTestDialog";
import { riskHelp } from "./riskHelp";
import { riskBoundaryNote, riskFromFraction, riskFromInput } from "./riskPercent";
import type { RiskValue } from "./riskPercent";

type PluginId = "sampling-z14" | "sampling-z19" | "sampling-squeglia";
type Parameters = VariableTestConfiguration["parameters"];
type RiskKey = "limiting_quality" | "beta" | "aql" | "alpha";
const riskLabels: Record<RiskKey, string> = {
  limiting_quality: "Limiting quality",
  beta: "Beta",
  aql: "AQL",
  alpha: "Alpha",
};
type Plan = {
  id: string;
  name: string;
  description: string | null;
  characteristic: string;
  severity: string | null;
  plugin_id: PluginId;
  parameters: Parameters;
  material_ids: string[];
  sampling_unit_size: number | null;
  limit_direction: "upper" | "lower" | "both" | null;
  specification_limit: number | null;
};
type Form = Omit<Plan, "id" | "parameters" | "specification_limit" | "sampling_unit_size" | "plugin_id"> & {
  plugin_id: PluginId | "";
  sampling_unit_size: string;
  limiting_quality: RiskValue;
  beta: RiskValue;
  aql: RiskValue;
  alpha: RiskValue;
  lower_limit: string;
  upper_limit: string;
  sample_size: string;
  max_nonconforming: RiskValue;
  variable_method: "risk" | "manual-m";
};

const emptyForm = (): Form => ({
  name: "", description: "", characteristic: "", severity: "", plugin_id: "",
  material_ids: [], limiting_quality: riskFromFraction(0.1), beta: riskFromFraction(0.1),
  aql: riskFromFraction(0.01), alpha: riskFromFraction(0.05),
  limit_direction: null,
  sampling_unit_size: "", lower_limit: "", upper_limit: "", sample_size: "",
  max_nonconforming: riskFromInput(""),
  variable_method: "risk",
});
const names: Record<PluginId, string> = {
  "sampling-z14": "Z1.4 Attribute Sampling Plan",
  "sampling-z19": "Z1.9 Variable Sampling Plan",
  "sampling-squeglia": "Squeglia Zero-Acceptance Sampling Plan",
};

function requiredNumber(value: string, label: string): number {
  const number = Number(value);
  if (!value.trim() || !Number.isFinite(number)) throw new Error(`Enter a valid ${label}.`);
  return number;
}

function planParameters(form: Form): Parameters {
  const { limiting_quality, beta, aql, alpha, lower_limit, upper_limit, sample_size, max_nonconforming } = form;
  if (form.plugin_id === "sampling-z19" && form.limit_direction !== "both" && form.variable_method === "manual-m") {
    if (aql.fraction === null || max_nonconforming.fraction === null) throw new Error("Enter the AQL and maximum nonconforming percentages");
    return {
      method: "manual-m", aql: aql.fraction, sample_size: requiredNumber(sample_size, "sample size"),
      max_nonconforming: max_nonconforming.fraction,
    };
  }
  if (form.plugin_id === "sampling-z19" && form.limit_direction === "both") {
    if (aql.fraction === null || max_nonconforming.fraction === null) throw new Error("Enter the AQL and maximum nonconforming percentages");
    const lower = requiredNumber(lower_limit, "lower specification limit");
    const upper = requiredNumber(upper_limit, "upper specification limit");
    if (lower >= upper) throw new Error("Lower specification limit must be less than upper specification limit");
    return {
      aql: aql.fraction, sample_size: requiredNumber(sample_size, "sample size"),
      lower_limit: lower, upper_limit: upper, max_nonconforming: max_nonconforming.fraction,
    };
  }
  if (limiting_quality.fraction === null || beta.fraction === null) throw new Error("Enter the quality and risk percentages");
  const parameters: Parameters = { limiting_quality: limiting_quality.fraction, beta: beta.fraction };
  if (form.plugin_id !== "sampling-squeglia") {
    if (aql.fraction === null || alpha.fraction === null) throw new Error("Enter the AQL and alpha percentages");
    parameters.aql = aql.fraction;
    parameters.alpha = alpha.fraction;
  }
  return parameters;
}

function selectedSpecificationLimit(form: Form): number | null {
  if (!form.limit_direction) throw new Error("Select at least one specification limit.");
  if (form.limit_direction === "both") return null;
  return requiredNumber(
    form.limit_direction === "lower" ? form.lower_limit : form.upper_limit,
    `${form.limit_direction} specification limit`,
  );
}

function validSpecificationLimits(form: Form): boolean {
  const valid = (value: string) => value.trim() !== "" && Number.isFinite(Number(value));
  if (form.limit_direction === "lower") return valid(form.lower_limit);
  if (form.limit_direction === "upper") return valid(form.upper_limit);
  if (form.limit_direction === "both") {
    return valid(form.lower_limit) && valid(form.upper_limit) && Number(form.lower_limit) < Number(form.upper_limit);
  }
  return false;
}

export default function SamplingPlansPage() {
  const qc = useQueryClient();
  const [form, setForm] = useState<Form>(emptyForm);
  const [editing, setEditing] = useState<string | null>(null);
  const [cloneTarget, setCloneTarget] = useState<Plan | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [showTest, setShowTest] = useState(false);
  const [typeFilter, setTypeFilter] = useState("raw");
  const plans = useQuery({
    queryKey: ["sampling-plans"],
    queryFn: async () => (await api.get<ApiListResponse<Plan>>("/sampling-plans")).data.data,
  });
  const materials = useQuery({ queryKey: ["sampling-plan-materials"], queryFn: fetchAllMaterials });
  const plugins = usePlugins();
  const enabled = new Set((plugins.data?.data ?? []).filter((p) => p.is_running).map((p) => p.id));
  const canCreatePlan = !plugins.isLoading && !plugins.error
    && (Object.keys(names) as PluginId[]).some((id) => enabled.has(id));
  const save = useMutation({
    mutationFn: async () => {
      if (!form.plugin_id) throw new Error("Select a sampling plan type");
      const parameters = planParameters(form);
      const body = {
        name: form.name, description: form.description, characteristic: form.characteristic,
        severity: form.severity, plugin_id: form.plugin_id, material_ids: form.material_ids, parameters,
        sampling_unit_size: form.sampling_unit_size === "" ? null : Number(form.sampling_unit_size),
        limit_direction: form.plugin_id === "sampling-z19" ? form.limit_direction : null,
        specification_limit: form.plugin_id === "sampling-z19" ? selectedSpecificationLimit(form) : null,
      };
      return editing
        ? api.put(`/sampling-plans/${editing}`, body)
        : api.post("/sampling-plans", body);
    },
    onSuccess: async () => {
      setEditing(null);
      setShowForm(false);
      setForm(emptyForm());
      await qc.invalidateQueries({ queryKey: ["sampling-plans"] });
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.delete(`/sampling-plans/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["sampling-plans"] }),
  });
  const clone = useMutation({
    mutationFn: ({ plan, name }: { plan: Plan; name: string }) => api.post("/sampling-plans", {
      name, description: plan.description, characteristic: plan.characteristic,
      severity: plan.severity, plugin_id: plan.plugin_id, parameters: plan.parameters,
      material_ids: plan.material_ids, sampling_unit_size: plan.sampling_unit_size,
      limit_direction: plan.limit_direction, specification_limit: plan.specification_limit,
    }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["sampling-plans"] }),
  });
  const handleClone = async (name: string) => {
    await clone.mutateAsync({ plan: cloneTarget!, name });
    setCloneTarget(null);
  };
  const set = <K extends keyof Form>(key: K, value: Form[K]) =>
    setForm((current) => ({ ...current, [key]: value }));
  const setLimitChecked = (side: "lower" | "upper", checked: boolean) => {
    setForm((current) => {
      const lower = side === "lower" ? checked : current.limit_direction === "lower" || current.limit_direction === "both";
      const upper = side === "upper" ? checked : current.limit_direction === "upper" || current.limit_direction === "both";
      return { ...current, limit_direction: lower && upper ? "both" : lower ? "lower" : upper ? "upper" : null };
    });
  };
  const manualVariable = form.plugin_id === "sampling-z19"
    && (form.limit_direction === "both" || form.variable_method === "manual-m");
  const riskDescription = (key: RiskKey) =>
    key === "aql" && manualVariable
      ? `AQL is recorded for reference only; it does not determine the sample size or M in this custom ${form.limit_direction === "both" ? "two-sided" : "one-sided"} plan. Enter a percentage.`
      : riskHelp[key];
  const edit = (plan: Plan) => {
    setEditing(plan.id);
    setShowForm(true);
    setForm({
      name: plan.name, description: plan.description, characteristic: plan.characteristic,
      severity: plan.severity && ["Critical", "Major", "Minor"].includes(plan.severity) ? plan.severity : null, plugin_id: plan.plugin_id, material_ids: plan.material_ids,
      limiting_quality: riskFromFraction("limiting_quality" in plan.parameters ? plan.parameters.limiting_quality : 0.1),
      beta: riskFromFraction("beta" in plan.parameters ? plan.parameters.beta : 0.1),
      aql: riskFromFraction(plan.parameters.aql ?? 0.01),
      alpha: riskFromFraction("alpha" in plan.parameters ? plan.parameters.alpha ?? 0.05 : 0.05),
      limit_direction: plan.limit_direction,
      sampling_unit_size: plan.sampling_unit_size == null ? "" : String(plan.sampling_unit_size),
      lower_limit: "lower_limit" in plan.parameters ? String(plan.parameters.lower_limit)
        : plan.limit_direction === "lower" && plan.specification_limit != null ? String(plan.specification_limit) : "",
      upper_limit: "upper_limit" in plan.parameters ? String(plan.parameters.upper_limit)
        : plan.limit_direction === "upper" && plan.specification_limit != null ? String(plan.specification_limit) : "",
      sample_size: "sample_size" in plan.parameters ? String(plan.parameters.sample_size) : "",
      max_nonconforming: "max_nonconforming" in plan.parameters
        ? riskFromFraction(plan.parameters.max_nonconforming) : riskFromInput(""),
      variable_method: "method" in plan.parameters && plan.parameters.method === "manual-m" ? "manual-m" : "risk",
    });
  };
  const error = save.error || remove.error;
  const closeForm = () => { setEditing(null); setShowForm(false); setForm(emptyForm()); save.reset(); };
  const errorMessage = error && typeof error === "object" && "response" in error
    ? (error as { response?: { data?: { error?: { message?: string } } } }).response?.data?.error?.message
    : error instanceof Error ? error.message : undefined;
  const input = "block w-full min-w-0 rounded border border-gray-300 px-2 py-1 text-sm";
  const riskField = (key: RiskKey, active = true) => <div key={key} className="min-w-0">
    <label className="block text-sm" title={riskDescription(key)}><span className="block">{riskLabels[key]}</span>
      <span className="flex items-center gap-2">
        <input className={input} required={active} disabled={!active} type="number" step="any" min="0" max="100" title={riskDescription(key)} aria-label={riskLabels[key]} aria-describedby={`plan-risk-help-${key}`} value={form[key].display} onChange={(e) => set(key, riskFromInput(e.target.value))} onBlur={() => { if (form[key].fraction !== null) set(key, riskFromFraction(form[key].fraction)); }} />
        <span aria-hidden="true">%</span>
      </span>
    </label>
    <span id={`plan-risk-help-${key}`} className="sr-only">{riskDescription(key)}</span>
    {active && riskBoundaryNote(form[key]) && <p className="text-xs text-amber-700">{riskBoundaryNote(form[key])}</p>}
  </div>;
  const samplingPlanField = <label className="block min-w-0 text-sm">Sampling plan<select required className={input} value={form.plugin_id} onChange={(e) => {
    const value = e.target.value;
    if (value === "" || value === "sampling-z14" || value === "sampling-z19" || value === "sampling-squeglia") set("plugin_id", value);
  }}>
    <option value="">Select a sampling plan</option>
    {(Object.keys(names) as PluginId[]).map((id) => <option key={id} value={id}>{names[id]}{enabled.has(id) ? "" : " (disabled)"}</option>)}
  </select></label>;
  const nameField = <label className="block min-w-0 text-sm">Name<input required className={input} value={form.name} onChange={(e) => set("name", e.target.value)} /></label>;
  const descriptionField = <label className="block min-w-0 text-sm">Description<input className={input} value={form.description ?? ""} onChange={(e) => set("description", e.target.value)} /></label>;
  const characteristicField = <label className="block min-w-0 text-sm">Characteristic<input required className={input} value={form.characteristic} onChange={(e) => set("characteristic", e.target.value)} /></label>;
  const severityField = <label className="block min-w-0 text-sm">Severity<select className={input} value={form.severity ?? ""} onChange={(e) => set("severity", e.target.value || null)}>
    <option value="">—</option>
    {["Critical", "Major", "Minor"].map((s) => <option key={s} value={s}>{s}</option>)}
  </select></label>;
  const unitSizeField = <label className="block min-w-0 text-sm">Sampling unit size (lot UOM)
    <input required type="number" step="any" min="0" className={input} value={form.sampling_unit_size} onChange={(e) => set("sampling_unit_size", e.target.value)} />
  </label>;

  return <div className="space-y-5">
    <div className="flex items-center justify-between">
      <h1 className="text-2xl font-bold">Sampling Plans</h1>
      <button
        onClick={() => { setEditing(null); setForm(emptyForm()); setShowForm(true); }}
        disabled={!canCreatePlan}
        className="inline-flex items-center gap-1.5 rounded-md bg-indigo-600 px-3 py-2 text-sm font-medium text-white shadow-sm hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-40"
      >
        <PlusIcon className="h-4 w-4" />
        New Plan
      </button>
    </div>
    {!plugins.isLoading && !plugins.error && !canCreatePlan && <p className="text-sm text-gray-500">
      Enable a sampling plan plugin to create a new plan.
    </p>}
    {(plans.error || materials.error || plugins.error) && <p role="alert" className="text-red-700">
      Failed to load plans, materials, or plugins. Editing is disabled.
    </p>}
    {remove.error && <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">{errorMessage ?? "Delete failed."}</p>}
    {showForm && <Dialog open onClose={closeForm} className="relative z-50">
      <div className="fixed inset-0 bg-black/30" aria-hidden="true" />
      <div className="fixed inset-0 flex items-center justify-center overflow-y-auto p-4">
        <DialogPanel className="my-4 w-[min(48rem,calc(100vw-2rem))] min-w-[min(20rem,calc(100vw-2rem))] max-w-[calc(100vw-2rem)] min-h-[min(16rem,calc(100vh-2rem))] max-h-[calc(100vh-2rem)] resize overflow-auto rounded-xl bg-white p-6 shadow-xl">
          <div className="mb-4 flex items-center justify-between">
            <DialogTitle className="text-lg font-semibold text-gray-900">{editing ? "Edit Sampling Plan" : "New Sampling Plan"}</DialogTitle>
            <button type="button" onClick={closeForm} className="rounded p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600" title="Close">
              <XMarkIcon className="h-5 w-5" />
            </button>
          </div>
    <form onSubmit={(event) => { event.preventDefault(); save.mutate(); }} className="space-y-3">
      {error && <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">{errorMessage ?? "Operation failed. Check the inputs and plugin status."}</p>}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {samplingPlanField}
          {form.plugin_id === "sampling-z19" && <div className="min-w-0">
            <label className="block text-sm" title={riskHelp.one_sided_method}>One-sided plan method
              <select className={input} title={riskHelp.one_sided_method} aria-describedby="one-sided-method-help" disabled={form.limit_direction === "both"} value={form.variable_method} onChange={(e) => set("variable_method", e.target.value === "manual-m" ? "manual-m" : "risk")}>
                <option value="risk">Risk-based acceptance constant</option>
                <option value="manual-m">Manual sample size and M</option>
              </select>
            </label>
            <span id="one-sided-method-help" className="sr-only">{riskHelp.one_sided_method}</span>
          </div>}
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">{nameField}{descriptionField}</div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">{characteristicField}{severityField}</div>
        {form.plugin_id === "sampling-z19" && <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {(["lower", "upper"] as const).map((side) => {
            const checked = form.limit_direction === side || form.limit_direction === "both";
            const label = `${side === "lower" ? "Lower" : "Upper"} specification limit`;
            return <div key={side} className="min-w-0">
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" aria-label={`Enable ${side} specification limit`} checked={checked} onChange={(e) => setLimitChecked(side, e.target.checked)} />
                {label} (measurement UOM)
              </label>
              <input type="number" step="any" className={input} disabled={!checked} required={checked} aria-label={`${label} (measurement UOM)`} value={form[`${side}_limit`]} onChange={(e) => set(`${side}_limit`, e.target.value)} />
            </div>;
          })}
        </div>}
        <div className="grid grid-cols-2 items-end gap-3">
          {unitSizeField}
          {form.plugin_id === "sampling-z19" && <label className="block min-w-0 text-sm" title={manualVariable ? undefined : "Sample size is calculated for each lot by the risk-based method."}>Sample size (sampling units)
            <input required={manualVariable} disabled={!manualVariable} type="number" min="3" max="10000" step="1" className={input} aria-label="Sample size (sampling units)" value={manualVariable ? form.sample_size : ""} onChange={(e) => set("sample_size", e.target.value)} />
          </label>}
        </div>
        {form.plugin_id && <div className={`grid items-end gap-3 ${form.plugin_id === "sampling-z14" || (form.plugin_id === "sampling-z19" && !manualVariable) ? "grid-cols-[repeat(auto-fit,minmax(7rem,1fr))]" : "grid-cols-2"}`}>
          {form.plugin_id !== "sampling-squeglia" && riskField("aql")}
          {!manualVariable && form.plugin_id !== "sampling-squeglia" && riskField("alpha")}
          {!manualVariable && riskField("limiting_quality")}
          {!manualVariable && riskField("beta")}
          {form.plugin_id === "sampling-z19" && <label className="block min-w-0 text-sm" title={riskHelp.max_nonconforming}><span className="block">Max nonconforming</span>
            <span className="flex items-center gap-2">
              <input required={manualVariable} disabled={!manualVariable} type="number" min="0" max="100" step="any" className={input} title={riskHelp.max_nonconforming} aria-label="Max nonconforming" aria-describedby="plan-max-nonconforming-help" value={form.max_nonconforming.display} onChange={(e) => set("max_nonconforming", riskFromInput(e.target.value))} onBlur={() => { if (form.max_nonconforming.fraction !== null) set("max_nonconforming", riskFromFraction(form.max_nonconforming.fraction)); }} />
              <span aria-hidden="true">%</span>
            </span>
            <span id="plan-max-nonconforming-help" className="sr-only">{riskHelp.max_nonconforming}</span>
            {manualVariable && riskBoundaryNote(form.max_nonconforming) && <span className="text-xs text-amber-700">{riskBoundaryNote(form.max_nonconforming)}</span>}
          </label>}
        </div>}
      <fieldset><legend className="text-sm">Materials</legend>
        <div className="mb-2 flex items-center gap-3">
          <label className="text-sm text-gray-700" htmlFor="plan-material-type">Filter by type:</label>
          <select
            id="plan-material-type"
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value)}
            className="rounded-md border border-gray-300 bg-white px-3 py-1.5 text-sm text-gray-700 shadow-sm"
          >
            <option value="">All types</option>
            {["raw", "intermediate", "finished"].map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
          <span className="text-xs text-gray-400">{form.material_ids.length} selected</span>
        </div>
        <div className="max-h-40 overflow-auto rounded border p-2">
          {(materials.data ?? []).filter((m) => !typeFilter || m.material_type === typeFilter).map((m) => <label key={m.id} className="block text-sm">
            <input type="checkbox" checked={form.material_ids.includes(m.id)} onChange={(e) => set("material_ids", e.target.checked ? [...form.material_ids, m.id] : form.material_ids.filter((id) => id !== m.id))} /> {m.code} — {m.name}
          </label>)}
        </div>
      </fieldset>
      <div className="flex justify-end gap-2">
        <button type="button" disabled={!form.plugin_id || (form.plugin_id === "sampling-z19" && !validSpecificationLimits(form))} onClick={() => setShowTest(true)} className="rounded-md border border-gray-300 px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-40">Test</button>
        <button type="button" onClick={closeForm} className="rounded-md border border-gray-300 px-3 py-2 text-sm text-gray-700 hover:bg-gray-50">Cancel</button>
        <button disabled={save.isPending || plans.isLoading || materials.isLoading || plugins.isLoading || !!plans.error || !!materials.error || !!plugins.error || !enabled.has(form.plugin_id)} className="rounded-md bg-indigo-600 px-3 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-40">{editing ? "Save" : "Create"}</button>
      </div>
    </form>
          {showTest && (form.plugin_id === "sampling-z14" || form.plugin_id === "sampling-squeglia") && <TestPlanDialog
            pluginId={form.plugin_id}
            samplingUnitSize={form.sampling_unit_size}
            aql={form.aql}
            limitingQuality={form.limiting_quality}
            beta={form.beta}
            onClose={(result) => {
              if (result) setForm((current) => ({
                ...current, sampling_unit_size: result.samplingUnitSize,
                aql: result.aql, limiting_quality: riskFromFraction(result.limiting_quality),
                beta: riskFromFraction(result.beta), alpha: result.alpha === undefined ? current.alpha : riskFromFraction(result.alpha),
              }));
              setShowTest(false);
            }}
          />}
          {showTest && form.plugin_id === "sampling-z19" && <VariableTestDialog
            manual={manualVariable}
            samplingUnitSize={form.sampling_unit_size}
            configuration={() => {
              if (!form.limit_direction) throw new Error("Select a limit direction.");
              return {
                limit_direction: form.limit_direction,
                specification_limit: selectedSpecificationLimit(form),
                parameters: planParameters(form),
              };
            }}
            onClose={() => setShowTest(false)}
          />}
        </DialogPanel>
      </div>
    </Dialog>}
    {plans.isLoading && <p className="text-sm text-gray-500">Loading sampling plans…</p>}
    {!plans.isLoading && !plans.error && <>
      <p className="text-xs text-gray-400">{(plans.data ?? []).length} sampling plan{(plans.data ?? []).length === 1 ? "" : "s"}</p>
      <div className="overflow-x-auto rounded-lg border border-gray-200 shadow-sm">
        <table className="min-w-full divide-y divide-gray-200">
          <thead className="bg-gray-50">
            <tr>
              {["Name", "Description", "Characteristic", "Sampling Plan", "Materials"].map((h) =>
                <th key={h} className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">{h}</th>)}
              <th className="px-4 py-3 text-right text-xs font-semibold uppercase tracking-wider text-gray-500">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100 bg-white">
            {(plans.data ?? []).map((plan) => <tr key={plan.id} className="hover:bg-gray-50">
              <td className="px-4 py-2.5 text-sm font-medium text-gray-900">{plan.name}</td>
              <td className="px-4 py-2.5 text-sm text-gray-600">{plan.description || "—"}</td>
              <td className="px-4 py-2.5 text-sm text-gray-600">{plan.characteristic}</td>
              <td className="px-4 py-2.5 text-sm text-gray-600">{names[plan.plugin_id]}{!enabled.has(plan.plugin_id) && " (disabled)"}</td>
              <td className="px-4 py-2.5 text-sm text-gray-600">{plan.material_ids.length}</td>
              <td className="px-4 py-2.5 text-right">
                <div className="flex items-center justify-end gap-1">
                  <button
                    onClick={() => setCloneTarget(plan)}
                    disabled={plugins.isLoading || !!plugins.error || !enabled.has(plan.plugin_id)}
                    className="rounded p-1 text-gray-400 hover:bg-indigo-50 hover:text-indigo-600 disabled:cursor-not-allowed disabled:opacity-40"
                    title={enabled.has(plan.plugin_id) ? "Clone" : "Enable this plan's plugin to clone"}
                    aria-label={`Clone sampling plan ${plan.name}`}
                  >
                    <DocumentDuplicateIcon className="h-4 w-4" />
                  </button>
                  <button onClick={() => edit(plan)} className="rounded p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600" title="Edit">
                    <PencilSquareIcon className="h-4 w-4" />
                  </button>
                  <button
                    onClick={() => { if (confirm(`Delete plan "${plan.name}"?`)) remove.mutate(plan.id); }}
                    disabled={remove.isPending}
                    className="rounded p-1 text-gray-400 hover:bg-red-50 hover:text-red-600 disabled:opacity-50"
                    title="Delete"
                  >
                    <TrashIcon className="h-4 w-4" />
                  </button>
                </div>
              </td>
            </tr>)}
            {(plans.data ?? []).length === 0 && <tr>
              <td colSpan={6} className="px-4 py-8 text-center text-sm text-gray-400">No sampling plans found.</td>
            </tr>}
          </tbody>
        </table>
      </div>
    </>}
    {cloneTarget && <CloneDialog
      title={`Clone Sampling Plan — ${cloneTarget.name}`}
      label="New Name"
      initialValue={cloneTarget.name}
      onClose={() => setCloneTarget(null)}
      onConfirm={handleClone}
    />}
  </div>;
}
