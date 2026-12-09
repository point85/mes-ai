import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { apiErrorMessage, fetchInspectionLog } from "../api";

export function InspectionLogPage() {
  const [cursors, setCursors] = useState<(string | undefined)[]>([undefined]);
  const cursor = cursors[cursors.length - 1];
  const log = useQuery({
    queryKey: ["inspection-log", cursor],
    queryFn: () => fetchInspectionLog(cursor),
    staleTime: 0,
    refetchOnWindowFocus: true,
  });

  return <div>
    <Link className="text-sm text-indigo-600 hover:underline" to="/inventory">Back to Inventory</Link>
    <h1 className="my-4 text-2xl font-bold text-gray-900">Inspection Log</h1>
    {log.isLoading && <p>Loading inspections...</p>}
    {log.error && <p role="alert" className="text-red-700">{apiErrorMessage(log.error)}</p>}
    {log.data && <>
      {log.data.data.length === 0 ? <p>No inspections found.</p> : <div className="overflow-x-auto rounded bg-white">
        <table className="w-full text-left text-sm">
          <thead className="bg-gray-50"><tr>
            <th className="p-3">Date &amp; time</th><th className="p-3">Lot</th><th className="p-3">Supplier</th>
            <th className="p-3">Plan</th><th className="p-3">Material</th><th className="p-3">Characteristic</th>
            <th className="p-3">Severity</th><th className="p-3">Result</th><th className="p-3">Details</th>
          </tr></thead>
          <tbody>{log.data.data.map((record) => <tr key={record.id} className="border-t border-gray-200">
            <td className="p-3">{new Date(record.inspected_at).toLocaleString()}</td>
            <td className="p-3">{record.lot_number}</td><td className="p-3">{record.supplier_name ?? "—"}</td>
            <td className="p-3">{record.plan_name}</td><td className="p-3">{record.material_name}</td>
            <td className="p-3">{record.characteristic}</td><td className="p-3">{record.severity ?? "—"}</td>
            <td className="p-3">{record.passed ? "PASS" : "FAIL"}</td>
            <td className="p-3"><details><summary className="cursor-pointer">View</summary>
              <p>Inspector: {record.inspector}</p>
              <pre className="max-w-sm overflow-auto whitespace-pre-wrap">{JSON.stringify({
                inputs: record.inputs, result: record.result, design: record.design, parameters: record.plan_parameters,
              }, null, 2)}</pre>
            </details></td>
          </tr>)}</tbody>
        </table>
      </div>}
      <div className="mt-4 flex gap-2">
        <button className="rounded border px-3 py-1" disabled={cursors.length === 1 || log.isFetching} onClick={() => setCursors((items) => items.slice(0, -1))}>Newer</button>
        <button className="rounded border px-3 py-1" disabled={!log.data.nextCursor || log.isFetching} onClick={() => {
          const nextCursor = log.data.nextCursor;
          if (nextCursor) setCursors((items) => [...items, nextCursor]);
        }}>Older</button>
      </div>
    </>}
  </div>;
}
