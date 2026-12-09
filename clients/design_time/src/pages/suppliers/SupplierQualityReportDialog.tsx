import { useRef, useState } from "react";
import { Dialog, DialogPanel, DialogTitle } from "@headlessui/react";
import { useQuery } from "@tanstack/react-query";
import axios from "axios";
import { fetchSupplierQualityReport } from "../../api/material";
import type { Supplier } from "../../types";

export default function SupplierQualityReportDialog({ supplier, onClose }: { supplier: Supplier; onClose: () => void }) {
  const reportElement = useRef<HTMLDivElement>(null);
  const [printError, setPrintError] = useState<string | null>(null);
  const report = useQuery({
    queryKey: ["supplier-quality-report", supplier.id],
    queryFn: () => fetchSupplierQualityReport(supplier.id),
    staleTime: 0,
    retry: false,
  });
  const reportError = axios.isAxiosError(report.error)
    ? report.error.response?.data?.error?.message ?? report.error.message
    : report.error instanceof Error ? report.error.message : "Request failed";

  function printReport() {
    if (!reportElement.current) return;
    const win = window.open("", "_blank", "width=1100,height=800,scrollbars=yes");
    if (!win) {
      setPrintError("Pop-up blocked. Allow pop-ups and try again.");
      return;
    }
    setPrintError(null);
    const doc = win.document;
    doc.title = `Supplier Quality Report - ${supplier.name}`;
    const style = doc.createElement("style");
    style.textContent = `
      body { font: 12px Arial, sans-serif; color: #111; padding: 24px; }
      h1 { font-size: 20px; color: #1e3a5f; }
      h2 { font-size: 15px; color: #1e3a5f; margin-top: 24px; }
      table { width: 100%; border-collapse: collapse; }
      th, td { padding: 6px; border-bottom: 1px solid #ddd; text-align: left; vertical-align: top; }
      th { background: #1e3a5f; color: white; }
      @media print { @page { size: A4 landscape; margin: 1cm; } body { padding: 0; } .no-print { display: none; } tr { break-inside: avoid; } }
    `;
    doc.head.appendChild(style);
    const button = doc.createElement("button");
    button.textContent = "Print / Save as PDF";
    button.className = "no-print";
    button.onclick = () => win.print();
    doc.body.appendChild(button);
    doc.body.appendChild(reportElement.current.cloneNode(true));
  }

  return <Dialog open onClose={onClose} className="relative z-50">
    <div className="fixed inset-0 bg-black/30" aria-hidden="true" />
    <div className="fixed inset-0 flex items-center justify-center overflow-y-auto p-4">
      <DialogPanel className="my-4 max-h-[90vh] w-full max-w-7xl overflow-auto rounded-xl bg-white p-6 shadow-xl">
        <div className="flex items-center justify-between gap-4">
          <DialogTitle className="text-lg font-semibold">Supplier Quality Report</DialogTitle>
          <div className="flex gap-2">
            <button type="button" className="rounded bg-indigo-600 px-3 py-2 text-sm text-white disabled:opacity-50" onClick={printReport} disabled={!report.data}>Print / Save as PDF</button>
            <button type="button" className="rounded border px-3 py-2 text-sm" onClick={onClose}>Close</button>
          </div>
        </div>
        {report.isLoading && <p className="mt-4">Loading report...</p>}
        {report.error && <p role="alert" className="mt-4 text-red-700">Failed to load supplier quality report. {reportError}</p>}
        {printError && <p role="alert" className="mt-4 text-red-700">{printError}</p>}
        {report.data && <div ref={reportElement} className="mt-4">
          <h1 className="text-xl font-bold">Supplier Quality Report</h1>
          <p>Supplier: {report.data.supplier.name}</p>
          <p>Description: {report.data.supplier.description || "—"}</p>
          <p>Source: {report.data.supplier.source_system}</p>
          <p>Lots received: {report.data.lots_received}; Lots inspected: {report.data.lots_inspected}</p>
          <h2 className="mt-5 text-lg font-semibold">IQA Failures</h2>
          <div className="overflow-x-auto"><table className="w-full text-left text-sm">
            <thead><tr>
              <th className="p-2">Date &amp; time</th><th className="p-2">Supplier</th><th className="p-2">Plan</th>
              <th className="p-2">Type</th><th className="p-2">Lot</th><th className="p-2">Material</th>
              <th className="p-2">Characteristic</th><th className="p-2">Severity</th><th className="p-2">Units inspected</th>
            </tr></thead>
            <tbody>{report.data.failures.map((failure, index) => <tr key={index} className="border-t">
              <td className="p-2">{new Date(failure.inspected_at).toLocaleString()}</td>
              <td className="p-2">{failure.supplier_name ?? "—"}</td><td className="p-2">{failure.plan_name}</td>
              <td className="p-2">{failure.sampling_plan_type}</td><td className="p-2">{failure.lot_number}</td>
              <td className="p-2">{failure.material_name}</td><td className="p-2">{failure.characteristic}</td>
              <td className="p-2">{failure.severity ?? "—"}</td><td className="p-2">{failure.units_inspected}</td>
            </tr>)}</tbody>
          </table></div>
          {report.data.failures.length === 0 && <p>No IQA failures found.</p>}
        </div>}
      </DialogPanel>
    </div>
  </Dialog>;
}
