import { useState } from "react";
import { Dialog, DialogPanel, DialogTitle } from "@headlessui/react";
import { useMutation } from "@tanstack/react-query";
import api from "../../api/client";
import { riskHelp } from "./riskHelp";
import { riskBoundaryNote, riskFromFraction, riskFromInput } from "./riskPercent";
import type { RiskValue } from "./riskPercent";

type RiskResult = { lot_size: number; limiting_quality: number; beta: number; alpha?: number };
type AppliedResult = RiskResult & { samplingUnitSize: string; aql: RiskValue };
type TestForm = {
  lotQuantity: string; aql: RiskValue; sampleSize: string; acceptance: string; rejection: string;
};

function errorMessage(error: unknown): string {
  const response = error && typeof error === "object" && "response" in error
    ? (error as { response?: { data?: { error?: {
        message?: string; details?: { errors?: { msg?: string }[] };
      } } } }).response?.data?.error
    : undefined;
  return response?.details?.errors?.map((item) => item.msg?.replace(/^Value error, /, ""))
    .filter(Boolean).join("; ") || response?.message || (error instanceof Error ? error.message : "Calculation failed.");
}

export default function TestPlanDialog({ pluginId, samplingUnitSize, aql, limitingQuality, beta, onClose }: {
  pluginId: "sampling-z14" | "sampling-squeglia";
  samplingUnitSize: string;
  aql: RiskValue;
  limitingQuality: RiskValue;
  beta: RiskValue;
  onClose: (result?: AppliedResult) => void;
}) {
  const [form, setForm] = useState<TestForm>({
    lotQuantity: "", aql, sampleSize: "", acceptance: "", rejection: "",
  });
  const validSamplingUnitSize = () => {
    if (!samplingUnitSize.trim() || !Number.isFinite(Number(samplingUnitSize)) || Number(samplingUnitSize) <= 0) {
      throw new Error("Enter a positive sampling unit size in the sampling plan editor.");
    }
    return Number(samplingUnitSize);
  };
  const test = useMutation({
    mutationFn: async () => {
      if (pluginId === "sampling-squeglia" && limitingQuality.fraction === null) {
        throw new Error("Enter the limiting quality percentage in the sampling plan editor.");
      }
      if (limitingQuality.fraction === null || (pluginId === "sampling-z14" && form.aql.fraction === null)) {
        throw new Error("Enter the AQL and limiting quality percentages");
      }
      const unitSize = validSamplingUnitSize();
      let sampleSize = Number(form.sampleSize);
      if (pluginId === "sampling-squeglia" && !form.sampleSize.trim()) {
        if (limitingQuality.fraction <= 0 || limitingQuality.fraction >= 1
            || beta.fraction === null || beta.fraction <= 0 || beta.fraction >= 1) {
          throw new Error("Enter limiting quality and beta percentages between 0 and 100 in the sampling plan editor.");
        }
        const suggestion = await api.post<{ data: { sample_size: number } }>("/sampling-plans/test-zero-acceptance", {
          lot_quantity: Number(form.lotQuantity), sampling_unit_size: unitSize,
          limiting_quality: limitingQuality.fraction, beta: beta.fraction,
        });
        sampleSize = suggestion.data.data.sample_size;
        setForm((current) => ({ ...current, sampleSize: String(sampleSize) }));
      }
      const response = await api.post<{ data: RiskResult }>("/sampling-plans/test", {
        plugin_id: pluginId,
        lot_quantity: Number(form.lotQuantity),
        sampling_unit_size: unitSize,
        sample_size: sampleSize,
        acceptance_number: pluginId === "sampling-squeglia" ? 0 : Number(form.acceptance),
        rejection_number: pluginId === "sampling-squeglia" ? 1 : Number(form.rejection),
        limiting_quality: limitingQuality.fraction,
        ...(pluginId === "sampling-z14" ? { aql: form.aql.fraction } : {}),
      });
      return response.data.data;
    },
  });
  const update = (key: Exclude<keyof TestForm, "aql">, value: string) => {
    setForm((current) => ({
      ...current, [key]: value,
      ...(pluginId === "sampling-squeglia" && key === "lotQuantity" ? { sampleSize: "" } : {}),
    }));
    test.reset();
  };
  const pending = test.isPending;
  const cancel = () => {
    if (pending) return;
    onClose();
  };
  const save = () => {
    if (!pending && test.data) {
      onClose({ ...test.data, samplingUnitSize, aql: form.aql });
    }
  };
  const input = "block w-full rounded border border-gray-300 px-2 py-1 text-sm";

  return <Dialog open onClose={cancel} className="relative z-[60]">
    <div className="fixed inset-0 bg-black/30" aria-hidden="true" />
    <div className="fixed inset-0 flex items-center justify-center overflow-y-auto p-4">
      <DialogPanel className="my-4 w-full max-w-lg rounded-xl bg-white p-6 shadow-xl">
        <DialogTitle className="text-lg font-semibold">Test Sampling Plan</DialogTitle>
        <p className="mt-2 text-sm text-gray-600">
          The current <span title={riskHelp.limiting_quality}>limiting quality ({limitingQuality.display ? `${limitingQuality.display}%` : "not set"})</span> is kept fixed. Lot size is a quantity in the material's UoM; partial sampling units are rounded down.
          {" The sampling unit size comes from the sampling plan editor."}
          {pluginId === "sampling-squeglia" && " Enter a lot size and execute with sample size blank to calculate it from the editor's limiting quality and beta, then verify the plan. Enter or change a sample size and execute to calculate beta."}
        </p>
        {riskBoundaryNote(limitingQuality) && <p className="text-xs text-amber-700">{riskBoundaryNote(limitingQuality)}</p>}
        <form className="mt-4 space-y-3" onSubmit={(event) => { event.preventDefault(); test.mutate(); }}>
          <label className="block text-sm">Lot size
            <input required type="number" min="0" step="any" className={input} disabled={pending} value={form.lotQuantity} onChange={(e) => update("lotQuantity", e.target.value)} />
          </label>
          {pluginId === "sampling-z14" && <div>
            <label className="block text-sm" title={riskHelp.aql}>AQL
              <span className="flex items-center gap-2">
                <input required type="number" min="0" max="100" step="any" className={input} title={riskHelp.aql} aria-label="AQL" aria-describedby="test-risk-help-aql" disabled={test.isPending} value={form.aql.display} onChange={(e) => { setForm((current) => ({ ...current, aql: riskFromInput(e.target.value) })); test.reset(); }} onBlur={() => setForm((current) => current.aql.fraction === null ? current : { ...current, aql: riskFromFraction(current.aql.fraction) })} />
                <span aria-hidden="true">%</span>
              </span>
            </label>
            <span id="test-risk-help-aql" className="sr-only">{riskHelp.aql}</span>
            {riskBoundaryNote(form.aql) && <p className="text-xs text-amber-700">{riskBoundaryNote(form.aql)}</p>}
          </div>}
          <div className="grid grid-cols-2 gap-3">
            {([
              ["sampleSize", "Sample size", 1],
              ...(pluginId === "sampling-z14" ? [
                ["acceptance", "Acceptance number", 0],
                ["rejection", "Rejection number", 1],
              ] as const : []),
            ] as const).map(([key, label, min]) => <label key={key} className="block text-sm">{label}
              <input required={pluginId === "sampling-z14"} type="number" min={min} step="1" className={input} disabled={pending} value={form[key]} onChange={(e) => update(key, e.target.value)} />
            </label>)}
          </div>
          {test.error && <p role="alert" className="rounded bg-red-50 p-3 text-sm text-red-700">{errorMessage(test.error)}</p>}
          {test.data && <div role="status" className="rounded bg-green-50 p-3 text-sm text-green-800">
            <p>Verified for {test.data.lot_size} sampling units.</p>
            {pluginId === "sampling-squeglia" && <p>Acceptance number: 0; rejection number: 1.</p>}
            <p title={riskHelp.limiting_quality}>Limiting quality: {riskFromFraction(test.data.limiting_quality).display}%</p>
            {riskBoundaryNote(riskFromFraction(test.data.limiting_quality)) && <p>{riskBoundaryNote(riskFromFraction(test.data.limiting_quality))}</p>}
            {test.data.alpha !== undefined && <p title={riskHelp.alpha}>Alpha: {riskFromFraction(test.data.alpha).display}%</p>}
            {test.data.alpha !== undefined && riskBoundaryNote(riskFromFraction(test.data.alpha)) && <p>{riskBoundaryNote(riskFromFraction(test.data.alpha))}</p>}
            <p title={riskHelp.beta}>Beta: {riskFromFraction(test.data.beta).display}%</p>
            {riskBoundaryNote(riskFromFraction(test.data.beta)) && <p>{riskBoundaryNote(riskFromFraction(test.data.beta))}</p>}
            <p>Percentages are rounded for display; full precision is retained until edited.</p>
            <p>Save to copy these values to the sampling plan.</p>
          </div>}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={cancel} disabled={pending} className="rounded-md border px-3 py-2 text-sm disabled:opacity-40">Cancel</button>
            <button type="button" onClick={save} disabled={pending || !test.data} className="rounded-md border px-3 py-2 text-sm disabled:opacity-40">Save</button>
            <button type="submit" disabled={pending} className="rounded-md bg-indigo-600 px-3 py-2 text-sm font-medium text-white disabled:opacity-40">
              {pending ? "Calculating..." : "Execute"}
            </button>
          </div>
        </form>
      </DialogPanel>
    </div>
  </Dialog>;
}
