import { useEffect, useRef, useState } from "react";
import { Dialog, DialogPanel, DialogTitle, Tab, TabGroup, TabList, TabPanel, TabPanels } from "@headlessui/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiErrorMessage, executeInspection, fetchInspectionCycle, previewInspection, saveMeasurementDraft, startInspectionCycle } from "../api";
import type { InspectionCycleState, InspectionDesign, InspectionResult, MeasurementDraft, SamplingInspection, SamplingPlan } from "../api";
import type { MaterialLot } from "../types";

function VariableResult({ result }: { result: unknown }) {
  if (!result || typeof result !== "object") return null;
  if (
    "mean" in result && typeof result.mean === "number"
    && "standard_deviation" in result && typeof result.standard_deviation === "number"
  ) {
    if ("quality_index" in result && typeof result.quality_index === "number") {
      if ("estimated_nonconforming" in result && typeof result.estimated_nonconforming === "number"
          && "max_nonconforming" in result && typeof result.max_nonconforming === "number") {
        return <>
          <p>Mean: {result.mean.toFixed(2)}; sample standard deviation: {result.standard_deviation.toFixed(2)}; quality index: {result.quality_index.toFixed(2)}.</p>
          <p>Estimated nonconforming: {(result.estimated_nonconforming * 100).toFixed(4)}%.</p>
          <p>Custom normal estimate, not a certified Z1.9 table lookup. The decision uses unrounded values.</p>
        </>;
      }
      return <p>Mean: {result.mean.toFixed(2)}; sample standard deviation: {result.standard_deviation.toFixed(2)}; quality index: {result.quality_index.toFixed(2)}</p>;
    }
    if (
      "lower_quality_index" in result && typeof result.lower_quality_index === "number"
      && "upper_quality_index" in result && typeof result.upper_quality_index === "number"
      && "lower_nonconforming" in result && typeof result.lower_nonconforming === "number"
      && "upper_nonconforming" in result && typeof result.upper_nonconforming === "number"
      && "total_nonconforming" in result && typeof result.total_nonconforming === "number"
      && "max_nonconforming" in result && typeof result.max_nonconforming === "number"
    ) {
      return <>
        <p>Mean: {result.mean.toFixed(2)}; sample standard deviation: {result.standard_deviation.toFixed(2)}; lower quality index: {result.lower_quality_index.toFixed(2)}; upper quality index: {result.upper_quality_index.toFixed(2)}.</p>
        <p>Estimated nonconforming: lower {(result.lower_nonconforming * 100).toFixed(4)}%; upper {(result.upper_nonconforming * 100).toFixed(4)}%; total {(result.total_nonconforming * 100).toFixed(4)}%.</p>
        <p>Custom normal estimate, not a certified Z1.9 table lookup. Percentages are rounded for display; the decision uses unrounded values.</p>
      </>;
    }
  }
  return null;
}

function InspectionEntry({ plan, lot, cycleId, design, draft, selected, disabled, saving, setSaving, onDraftSaved, reloading, reloadVersion, onReload, onClose, onComplete }: {
  plan: SamplingPlan; lot: MaterialLot; design: InspectionDesign; disabled: boolean; reloading: boolean;
  cycleId: string; draft?: MeasurementDraft; selected: boolean; saving: boolean; setSaving: (saving: boolean) => void;
  onDraftSaved: (planId: string, cycleId: string, draft: MeasurementDraft) => void;
  reloadVersion: number; onReload: () => void; onClose: () => void; onComplete: (result: InspectionResult) => void;
}) {
  const [count, setCount] = useState("");
  const [readings, setReadings] = useState<string[]>(() => draft?.measurements ?? Array(design.sample_size).fill(""));
  const [draftVersion, setDraftVersion] = useState(draft?.version ?? 0);
  const firstEmptyRef = useRef<HTMLInputElement>(null);
  const firstEmpty = readings.findIndex((reading) => !reading.trim());
  useEffect(() => {
    if (selected && !disabled && !saving) firstEmptyRef.current?.focus();
  }, [selected, disabled, saving]);
  const save = useMutation({
    mutationFn: () => saveMeasurementDraft(plan.id, lot.id, cycleId, design.design_token, draftVersion, readings),
    onMutate: () => setSaving(true),
    onSuccess: (saved) => { setDraftVersion(saved.version); onDraftSaved(plan.id, cycleId, saved); },
    onSettled: () => setSaving(false),
  });
  const execution = useMutation({
    mutationFn: () => {
      if (design.plan.plugin_id === "sampling-z19") {
        const measurements = readings.map((reading, index) => {
          const value = reading.trim();
          if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(value) || !Number.isFinite(Number(value))) {
            throw new Error(`Enter a finite measurement for unit ${index + 1}.`);
          }
          return Number(value);
        });
        return executeInspection(plan.id, lot.id, design.design_token, { measurements, draft_version: draftVersion });
      }
      if (!/^\d+$/.test(count) || !Number.isSafeInteger(Number(count))) {
        throw new Error("Enter a whole number of nonconforming units.");
      }
      return executeInspection(plan.id, lot.id, design.design_token, { nonconforming: Number(count) });
    },
    onSuccess: onComplete,
  });
  const inputError = execution.error instanceof Error && !("response" in execution.error)
    ? execution.error.message : execution.error ? apiErrorMessage(execution.error) : null;
  const resetExecution = execution.reset;
  useEffect(() => { resetExecution(); }, [reloadVersion, resetExecution]);

  return <>
    {design.plan.plugin_id === "sampling-z19"
      ? <div className="@container">
          <div className="grid grid-cols-1 gap-3 @min-[20rem]:grid-cols-2 @min-[36rem]:grid-cols-4">
            {readings.map((value, index) => <label key={index} className="min-w-0 text-sm">
              Unit {index + 1}
              <input
                type="text" inputMode="decimal" aria-label={`Measurement for unit ${index + 1}`}
                ref={index === firstEmpty ? firstEmptyRef : undefined}
                className="input-field mt-1" value={value} disabled={disabled || saving || execution.isPending}
                onChange={(event) => {
                  const nextValue = event.target.value;
                  setReadings((current) => current.map((item, i) => i === index ? nextValue : item));
                  execution.reset();
                  save.reset();
                }}
              />
            </label>)}
          </div>
        </div>
      : <label className="block text-sm">Number of nonconforming units
          <input className="input-field mt-1 w-24" type="number" min="0" max={design.sample_size} step="1" value={count} disabled={disabled || execution.isPending} onChange={(event) => { setCount(event.target.value); execution.reset(); }} />
        </label>}
    {inputError && <p role="alert" className="text-sm text-red-700">{inputError}</p>}
    {save.error && <p role="alert" className="text-sm text-red-700">{apiErrorMessage(save.error)}</p>}
    {save.isSuccess && <p role="status" className="text-sm text-green-700">Measurements saved.</p>}
    {execution.data && <div role="status" className={`rounded p-3 text-sm ${execution.data.passed ? "bg-green-50 text-green-800" : "bg-red-50 text-red-800"}`}>
      <strong>{execution.data.passed ? "PASS" : "FAIL"}</strong>
      <VariableResult result={execution.data} />
      <p>Evaluated lot size: {execution.data.lot_size} units; sample size: {execution.data.sample_size}.</p>
    </div>}
    <div className="flex flex-wrap gap-2">
      <button type="button" className="btn-primary" disabled={disabled || saving || execution.isPending} onClick={() => execution.mutate()}>
        {execution.isPending ? "Executing..." : "Execute"}
      </button>
      {design.plan.plugin_id === "sampling-z19" && <button type="button" className="rounded border px-3 py-1 text-sm" disabled={disabled || saving || execution.isPending} onClick={() => save.mutate()}>
        {save.isPending ? "Saving..." : "Save"}
      </button>}
      <button type="button" className="rounded border px-3 py-1 text-sm" disabled={reloading || saving || execution.isPending} onClick={onReload}>Reload sampling plan</button>
      <button type="button" onClick={onClose} disabled={saving} className="rounded border px-3 py-1 text-sm">Close</button>
    </div>
  </>;
}

function PlanPanel({ plan, lot, uomSymbol, cycleId, draft, selected, completed, readOnly, saving, setSaving, onDraftSaved, onClose, onComplete }: {
  plan: SamplingPlan; lot: MaterialLot; uomSymbol: string | null; cycleId: string; completed?: SamplingInspection;
  draft?: MeasurementDraft; selected: boolean; readOnly: boolean; saving: boolean; setSaving: (saving: boolean) => void;
  onDraftSaved: (planId: string, cycleId: string, draft: MeasurementDraft) => void;
  onClose: () => void; onComplete: (result: InspectionResult, planName: string) => void;
}) {
  const [reloadVersion, setReloadVersion] = useState(0);
  const design = useQuery({
    queryKey: ["inspection-preview", plan.id, lot.id, cycleId],
    queryFn: () => previewInspection(plan.id, lot.id),
    retry: false,
    enabled: !completed && !readOnly,
    refetchOnWindowFocus: false,
  });
  const acceptanceConstant = design.data?.acceptability_constant;
  const isTwoSided = design.data?.plan.limit_direction === "both";
  const isManualM = design.data?.method === "manual-m";
  const invalidConstant = design.data?.plan.plugin_id === "sampling-z19"
    && !design.data.infeasible && !isTwoSided && !isManualM && (typeof acceptanceConstant !== "number" || !Number.isFinite(acceptanceConstant));
  const invalidManualM = design.data?.plan.plugin_id === "sampling-z19" && !design.data.infeasible && isManualM
    && (isTwoSided || typeof design.data.plan.specification_limit !== "number" || !Number.isFinite(design.data.plan.specification_limit)
      || typeof design.data.max_nonconforming !== "number" || !Number.isFinite(design.data.max_nonconforming)
      || design.data.max_nonconforming < 0 || design.data.max_nonconforming > 1);
  const invalidTwoSided = design.data?.plan.plugin_id === "sampling-z19" && !design.data.infeasible && isTwoSided
    && (typeof design.data.lower_limit !== "number" || !Number.isFinite(design.data.lower_limit)
      || typeof design.data.upper_limit !== "number" || !Number.isFinite(design.data.upper_limit)
      || typeof design.data.max_nonconforming !== "number" || !Number.isFinite(design.data.max_nonconforming)
      || design.data.lower_limit >= design.data.upper_limit
      || design.data.max_nonconforming < 0 || design.data.max_nonconforming > 1);
  const invalidDraft = !!draft && !!design.data && (draft.design_token !== design.data.design_token || draft.measurements.length !== design.data.sample_size);
  const canInspect = !completed && !readOnly && !!design.data && !invalidConstant && !invalidManualM && !invalidTwoSided && !invalidDraft && !design.data.infeasible;
  const reload = () => { setReloadVersion((version) => version + 1); void design.refetch(); };

  return <div className="space-y-4">
    {completed && <div role="status" className={`rounded p-3 text-sm ${completed.passed ? "bg-green-50 text-green-800" : "bg-red-50 text-red-800"}`}>
      <strong>{completed.passed ? "PASS" : "FAIL"}</strong>
      {completed.result.automatic === true && <p>Automatically passed because the sampling plan is infeasible.</p>}
      <VariableResult result={completed.result} />
      <p>Evaluated lot size: {String(completed.design.lot_size)} units; sample size: {String(completed.design.sample_size)}.</p>
    </div>}
    {!completed && readOnly && <p className="text-sm">Reopen QA to prepare a re-test for this plan.</p>}
    {!completed && !readOnly && <>
    {design.isLoading && <p>Calculating sampling plan...</p>}
    {design.error && <p role="alert" className="text-sm text-red-700">{apiErrorMessage(design.error)}</p>}
    {invalidConstant && <p role="alert" className="text-sm text-red-700">The sampling plan did not return a valid acceptance constant.</p>}
    {invalidManualM && <p role="alert" className="text-sm text-red-700">The sampling plan did not return a valid limit and maximum nonconforming.</p>}
    {invalidTwoSided && <p role="alert" className="text-sm text-red-700">The sampling plan did not return valid two-sided limits and maximum nonconforming.</p>}
    {invalidDraft && <p role="alert" className="text-sm text-red-700">Saved measurements do not match this sampling design. Contact an administrator before continuing.</p>}
    {design.data && !invalidConstant && !invalidManualM && !invalidTwoSided && !invalidDraft && !design.data.infeasible && <>
      <div>
        <p className="text-sm"><strong>{design.data.plan.name}</strong> — {design.data.plan.characteristic}{design.data.plan.severity ? ` (${design.data.plan.severity})` : ""}</p>
        {design.data.plan.description && <p className="text-sm text-gray-600">{design.data.plan.description}</p>}
        <p className="text-sm">Lot quantity: {design.data.lot_quantity}{uomSymbol ? ` ${uomSymbol}` : " (UOM unavailable)"}; sampling unit size: {design.data.sampling_unit_size}{uomSymbol ? ` ${uomSymbol}` : " (UOM unavailable)"}.</p>
        <p className="text-sm"><strong>Inspect {design.data.sample_size} units.</strong></p>
      </div>
      <InspectionEntry key={design.data.design_token} plan={plan} lot={lot} cycleId={cycleId} design={design.data} draft={draft} selected={selected} disabled={design.isFetching || !!design.error} saving={saving} setSaving={setSaving} onDraftSaved={onDraftSaved} reloading={design.isFetching} reloadVersion={reloadVersion} onReload={reload} onClose={onClose} onComplete={(result) => onComplete(result, plan.name)} />
    </>}
    {design.data?.infeasible && <p role="alert" className="text-sm text-red-700">This infeasible plan was not recorded. Start a new cycle to retry automatic evaluation.</p>}
    </>}
    {!canInspect && <div className="flex flex-wrap gap-2">
      {!completed && !readOnly && <button type="button" className="rounded border px-3 py-1 text-sm" disabled={saving || design.isFetching} onClick={reload}>Reload sampling plan</button>}
      <button type="button" onClick={onClose} disabled={saving} className="rounded border px-3 py-1 text-sm">Close</button>
    </div>}
  </div>;
}

export function QADialog({ lot, uomSymbol, onClose, onFailure }: {
  lot: MaterialLot; uomSymbol: string | null; onClose: () => void; onFailure: (lotId: string, planName: string) => void;
}) {
  const queryClient = useQueryClient();
  const [prepared, setPrepared] = useState(false);
  const [saving, setSaving] = useState(false);
  const preparationStarted = useRef(false);
  const cycleKey = ["inspection-cycle", lot.id];
  const cycle = useQuery({
    queryKey: cycleKey,
    queryFn: () => fetchInspectionCycle(lot.id),
    retry: false,
    staleTime: 0,
    refetchOnMount: "always",
    refetchOnWindowFocus: false,
  });
  const prepare = useMutation({
    mutationFn: ({ retest, expectedCycleId }: { retest: boolean; expectedCycleId?: string | null }) =>
      startInspectionCycle(lot.id, retest, expectedCycleId),
    onSuccess: (data) => {
      queryClient.setQueryData(cycleKey, data);
      setPrepared(true);
    },
  });
  const startPreparation = prepare.mutate;
  useEffect(() => {
    if (prepared || preparationStarted.current || cycle.isFetching || !cycle.isSuccess) return;
    const state = cycle.data;
    const retest = state.cycle
      ? state.cycle.state !== "pending" || (state.quarantined && state.cycle.purpose !== "retest")
      : state.quarantined;
    if (!state.cycle || retest) {
      preparationStarted.current = true;
      startPreparation({ retest, ...(retest ? { expectedCycleId: state.cycle?.id ?? null } : {}) });
    } else {
      setPrepared(true);
    }
  }, [prepared, cycle.isFetching, cycle.isSuccess, cycle.data, startPreparation]);
  const activeCycle = prepared ? cycle.data?.cycle : undefined;
  const plans = activeCycle?.plans.map((plan) => ({ ...plan, material_ids: [lot.material_id] })) ?? [];
  const completeInspection = (result: InspectionResult, planName: string) => {
    if (!result.passed) onFailure(lot.id, planName);
    void cycle.refetch();
  };
  const updateDraft = (planId: string, cycleId: string, draft: MeasurementDraft) => {
    queryClient.setQueryData<InspectionCycleState>(cycleKey, (state) => {
      if (!state?.cycle || state.cycle.id !== cycleId) return state;
      return { ...state, cycle: { ...state.cycle, measurement_drafts: { ...state.cycle.measurement_drafts, [planId]: draft } } };
    });
  };
  return <Dialog open onClose={() => { if (!saving) onClose(); }} className="relative z-50">
    <div className="fixed inset-0 bg-black/50" aria-hidden="true" />
    <div className="fixed inset-0 flex items-center justify-center p-4">
      <DialogPanel className="min-h-[min(12rem,calc(100vh-2rem))] max-h-[calc(100vh-2rem)] min-w-[min(20rem,calc(100vw-2rem))] w-[min(42rem,100%)] max-w-[calc(100vw-2rem)] resize overflow-auto rounded-lg bg-white p-6 shadow-xl">
        <div>
          <DialogTitle className="text-lg font-semibold">QA inspection — {lot.lot_number}</DialogTitle>
        </div>
        {!prepared && !cycle.error && !prepare.error && <p>Preparing inspection cycle...</p>}
        {cycle.error && <p role="alert" className="text-sm text-red-700">{apiErrorMessage(cycle.error)}</p>}
        {prepare.error && <p role="alert" className="text-sm text-red-700">{apiErrorMessage(prepare.error)} Close and reopen QA to retry.</p>}
        {prepared && cycle.data && (cycle.data.cycle || cycle.data.quarantined) && <div className="my-4 flex items-center justify-between gap-3">
          <p className="text-sm">{cycle.data.cycle ? `Cycle: ${cycle.data.cycle.purpose}; status: ${cycle.data.cycle.state}.` : "No inspection cycle has started."}</p>
        </div>}
        {prepared && cycle.data && !cycle.data.cycle && !cycle.data.quarantined && <p>No sampling plans are assigned to this lot.</p>}
        {activeCycle && <TabGroup key={activeCycle.id}>
          <TabList className="mb-4 flex flex-wrap gap-2" aria-label="Sampling plans">
            {plans.map((plan) => <Tab key={plan.id} className="rounded px-3 py-2 text-sm data-selected:bg-indigo-600 data-selected:text-white">{plan.name}</Tab>)}
          </TabList>
          <TabPanels>
            {plans.map((plan) => <TabPanel key={plan.id} unmount={false}>{({ selected }) => <PlanPanel key={activeCycle.id} plan={plan} lot={lot} uomSymbol={uomSymbol} cycleId={activeCycle.id} draft={activeCycle.measurement_drafts?.[plan.id]} selected={selected} completed={activeCycle.results.find((result) => result.plan_id === plan.id)} readOnly={activeCycle.state === "overridden" || activeCycle.state === "passed" || (!!cycle.data?.quarantined && activeCycle.purpose !== "retest")} saving={saving} setSaving={setSaving} onDraftSaved={updateDraft} onClose={onClose} onComplete={completeInspection} />}</TabPanel>)}
          </TabPanels>
        </TabGroup>}
        {(!activeCycle || !plans.length) && <div className="mt-4"><button type="button" onClick={onClose} className="rounded border px-3 py-1 text-sm">Close</button></div>}
      </DialogPanel>
    </div>
  </Dialog>;
}
