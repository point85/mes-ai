import { useState } from "react";
import { Dialog, DialogPanel, DialogTitle } from "@headlessui/react";
import { useMutation } from "@tanstack/react-query";
import api from "../../api/client";

type RiskParameters = { limiting_quality: number; beta: number; aql?: number; alpha?: number };
type TwoSidedParameters = {
  aql?: number; sample_size: number; lower_limit: number; upper_limit: number; max_nonconforming: number;
};
type OneSidedMParameters = { method: "manual-m"; aql?: number; sample_size: number; max_nonconforming: number };
export type VariableTestConfiguration = {
  limit_direction: "upper" | "lower" | "both";
  specification_limit: number | null;
  parameters: RiskParameters | TwoSidedParameters | OneSidedMParameters;
};
type TestResult = { passed: boolean; sample_size: number } & (
  | { limits: "one-sided"; method?: undefined; lot_size: number; quality_index: number; acceptability_constant: number }
  | { limits: "one-sided"; method: "manual-m"; quality_index: number; estimated_nonconforming: number; max_nonconforming: number; producer_risk?: number }
  | { limits: "two-sided"; lower_quality_index: number; upper_quality_index: number;
      lower_nonconforming: number; upper_nonconforming: number; total_nonconforming: number; max_nonconforming: number }
);

export default function VariableTestDialog({ manual, samplingUnitSize, configuration, onClose }: {
  manual: boolean;
  samplingUnitSize: string;
  configuration: () => VariableTestConfiguration;
  onClose: () => void;
}) {
  const [mean, setMean] = useState("");
  const [deviation, setDeviation] = useState("");
  const [lotQuantity, setLotQuantity] = useState("");
  const [unitSize, setUnitSize] = useState(samplingUnitSize);
  const test = useMutation({
    mutationFn: async () => {
      if (!mean.trim() || !Number.isFinite(Number(mean))) throw new Error("Enter a finite sample mean.");
      if (!deviation.trim() || !Number.isFinite(Number(deviation)) || Number(deviation) <= 0) {
        throw new Error("Enter a positive, finite sample standard deviation.");
      }
      if (!manual && (!lotQuantity.trim() || !unitSize.trim() || !Number.isFinite(Number(lotQuantity))
          || !Number.isFinite(Number(unitSize)) || Number(lotQuantity) <= 0 || Number(unitSize) <= 0)) {
        throw new Error("Enter a positive lot size and sampling unit size.");
      }
      const response = await api.post<{ data: TestResult }>("/sampling-plans/test-variable", {
        ...configuration(), mean: Number(mean), standard_deviation: Number(deviation),
        ...(!manual ? { lot_quantity: Number(lotQuantity), sampling_unit_size: Number(unitSize) } : {}),
      });
      return response.data.data;
    },
  });
  const close = () => { if (!test.isPending) onClose(); };
  const errorResponse = test.error && typeof test.error === "object" && "response" in test.error
    ? (test.error as { response?: { data?: { error?: { message?: string; details?: { errors?: { msg?: string }[] } } } } }).response?.data?.error
    : undefined;
  const error = errorResponse?.details?.errors?.map((item) => item.msg?.replace(/^Value error, /, ""))
    .filter(Boolean).join("; ") || errorResponse?.message || (test.error instanceof Error ? test.error.message : undefined);
  const input = "block w-full rounded border border-gray-300 px-2 py-1 text-sm";

  return <Dialog open onClose={close} className="relative z-[60]">
    <div className="fixed inset-0 bg-black/30" aria-hidden="true" />
    <div className="fixed inset-0 flex items-center justify-center overflow-y-auto p-4">
      <DialogPanel className="my-4 w-full max-w-lg rounded-xl bg-white p-6 shadow-xl">
        <DialogTitle className="text-lg font-semibold">Test Variable Sampling Plan</DialogTitle>
        <p className="mt-2 text-sm text-gray-600">
          This test uses the current editor values and does not save the plan or record an inspection.
          {manual && " Lot size is not checked for a manually configured test."}
        </p>
        <form className="mt-4 space-y-3" onSubmit={(event) => { event.preventDefault(); test.mutate(); }}>
          {!manual && <>
            <label className="block text-sm">Lot size
              <input required type="number" min="0" step="any" className={input} disabled={test.isPending} value={lotQuantity} onChange={(e) => { setLotQuantity(e.target.value); test.reset(); }} />
            </label>
            <label className="block text-sm">Sampling unit size
              <input required type="number" min="0" step="any" className={input} disabled={test.isPending} value={unitSize} onChange={(e) => { setUnitSize(e.target.value); test.reset(); }} />
            </label>
          </>}
          <label className="block text-sm">Sample mean (measurement UOM)
            <input required type="number" step="any" className={input} disabled={test.isPending} value={mean} onChange={(e) => { setMean(e.target.value); test.reset(); }} />
          </label>
          <label className="block text-sm">Sample standard deviation (measurement UOM)
            <input required type="number" min="0" step="any" className={input} disabled={test.isPending} value={deviation} onChange={(e) => { setDeviation(e.target.value); test.reset(); }} />
          </label>
          {test.error && <p role="alert" className="rounded bg-red-50 p-3 text-sm text-red-700">{error ?? "Calculation failed."}</p>}
          {test.data && <div role="status" className={`rounded p-3 text-sm ${test.data.passed ? "bg-green-50 text-green-800" : "bg-red-50 text-red-800"}`}>
            <strong>{test.data.passed ? "PASS" : "FAIL"}</strong>
            <p>Sample size: {test.data.sample_size}.</p>
            {test.data.limits === "one-sided" && test.data.method === "manual-m"
              ? <>
                  <p>Quality index: {test.data.quality_index.toFixed(4)}; estimated nonconforming: {(test.data.estimated_nonconforming * 100).toFixed(4)}%; maximum: {(test.data.max_nonconforming * 100).toFixed(4)}%.</p>
                  {test.data.producer_risk !== undefined && <p>Estimated alpha (producer risk at AQL): {(test.data.producer_risk * 100).toFixed(4)}%.</p>}
                  <p>Custom normal estimate, not a certified Z1.9 table lookup. The decision uses unrounded values.</p>
                </>
              : test.data.limits === "one-sided"
              ? <p>Lot size: {test.data.lot_size} sampling units; quality index: {test.data.quality_index.toFixed(4)}; acceptance constant: {test.data.acceptability_constant.toFixed(4)}.</p>
              : <>
                  <p>Lower quality index: {test.data.lower_quality_index.toFixed(4)}; upper quality index: {test.data.upper_quality_index.toFixed(4)}.</p>
                  <p>Estimated nonconforming: lower {(test.data.lower_nonconforming * 100).toFixed(4)}%; upper {(test.data.upper_nonconforming * 100).toFixed(4)}%; total {(test.data.total_nonconforming * 100).toFixed(4)}%; maximum {(test.data.max_nonconforming * 100).toFixed(4)}%.</p>
                  <p>Custom normal estimate, not a certified Z1.9 table lookup. The decision uses unrounded values.</p>
                </>}
          </div>}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={close} disabled={test.isPending} className="rounded-md border px-3 py-2 text-sm disabled:opacity-40">Close</button>
            <button type="submit" disabled={test.isPending} className="rounded-md bg-indigo-600 px-3 py-2 text-sm font-medium text-white disabled:opacity-40">
              {test.isPending ? "Calculating..." : "Execute"}
            </button>
          </div>
        </form>
      </DialogPanel>
    </div>
  </Dialog>;
}
