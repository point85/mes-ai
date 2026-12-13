import { useState } from "react";
import {
  PencilSquareIcon,
  PlusIcon,
  DocumentChartBarIcon,
  DocumentDuplicateIcon,
  TrashIcon,
} from "@heroicons/react/24/outline";
import { useQuery } from "@tanstack/react-query";
import { fetchSupplierMaterialDirectory } from "../../api/material";
import { useCreateSupplier, useDeleteSupplier } from "../../hooks/useMaterial";
import type { Supplier } from "../../types";
import CloneDialog from "../../components/CloneDialog";
import SupplierFormDialog from "./SupplierFormDialog";
import SupplierQualityReportDialog from "./SupplierQualityReportDialog";

function errorMessage(error: unknown): string {
  const responseError = error as {
    response?: {
      data?: {
        error?: { message?: string };
        detail?: string;
      };
    };
    message?: string;
  };
  return (
    responseError.response?.data?.error?.message
    ?? responseError.response?.data?.detail
    ?? responseError.message
    ?? "An error occurred"
  );
}

export default function SupplierListPage() {
  const [editing, setEditing] = useState<Supplier | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [cloneTarget, setCloneTarget] = useState<Supplier | null>(null);
  const [reportSupplier, setReportSupplier] = useState<Supplier | null>(null);
  const [materialId, setMaterialId] = useState("");
  const { data, isLoading, error } = useQuery({
    queryKey: ["suppliers", "material-directory"],
    queryFn: fetchSupplierMaterialDirectory,
    staleTime: 0,
    refetchOnWindowFocus: true,
  });
  const deleteMut = useDeleteSupplier();
  const createMut = useCreateSupplier();
  const selectedMaterial = data?.materials.find((material) => material.id === materialId);
  const suppliers = (data?.suppliers ?? []).filter(
    (supplier) => !materialId || selectedMaterial?.supplier_ids.includes(supplier.id),
  );
  const nameCounts = new Map<string, number>();
  data?.materials.forEach((material) => nameCounts.set(material.name, (nameCounts.get(material.name) ?? 0) + 1));

  const handleDelete = (supplier: Supplier) => {
    if (!confirm(`Delete supplier "${supplier.name}"? Suppliers assigned to materials or receipt lots cannot be deleted.`)) {
      return;
    }
    deleteMut.mutate(supplier.id);
  };

  const handleClone = async (name: string) => {
    await createMut.mutateAsync({
      name,
      description: cloneTarget!.description,
    });
    setCloneTarget(null);
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Suppliers</h1>
        </div>
        <button
          onClick={() => setShowCreate(true)}
          className="inline-flex items-center gap-1.5 rounded-md bg-indigo-600 px-3 py-2 text-sm font-medium text-white shadow-sm hover:bg-indigo-500"
        >
          <PlusIcon className="h-4 w-4" />
          New Supplier
        </button>
      </div>

      {deleteMut.error && (
        <div role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">
          {errorMessage(deleteMut.error)}
        </div>
      )}
      {isLoading && <p className="text-sm text-gray-500">Loading suppliers…</p>}
      {error && (
        <div role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">
          Failed to load suppliers. {errorMessage(error)}
        </div>
      )}

      {!isLoading && !error && (
        <>
          <div className="flex items-center gap-3">
            <label htmlFor="supplier-material-filter" className="text-sm font-medium text-gray-700">Filter by material:</label>
            <select
              id="supplier-material-filter"
              value={materialId}
              onChange={(event) => setMaterialId(event.target.value)}
              className="rounded-md border border-gray-300 bg-white px-3 py-1.5 text-sm text-gray-700 shadow-sm"
            >
              <option value="">All</option>
              {data?.materials.map((material) => <option key={material.id} value={material.id}>
                {material.name}{(nameCounts.get(material.name) ?? 0) > 1 ? ` — ${material.code}` : ""}
              </option>)}
            </select>
          </div>
          <p className="text-xs text-gray-400">
            {suppliers.length} supplier{suppliers.length === 1 ? "" : "s"}
          </p>
          <div className="overflow-x-auto rounded-lg border border-gray-200 shadow-sm">
            <table className="min-w-full divide-y divide-gray-200">
              <thead className="bg-gray-50">
                <tr>
                  <th className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">
                    Name
                  </th>
                  <th className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">
                    Description
                  </th>
                  <th className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">
                    Source
                  </th>
                  <th className="px-4 py-3 text-right text-xs font-semibold uppercase tracking-wider text-gray-500">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100 bg-white">
                {suppliers.map((supplier) => (
                  <tr key={supplier.id} className="hover:bg-gray-50">
                    <td className="px-4 py-2.5 text-sm font-medium text-gray-900">
                      {supplier.name}
                    </td>
                    <td className="px-4 py-2.5 text-sm text-gray-600">
                      {supplier.description || "—"}
                    </td>
                    <td className="px-4 py-2.5 text-sm capitalize text-gray-600">
                      {supplier.source_system}
                    </td>
                    <td className="px-4 py-2.5 text-right">
                      <div className="flex items-center justify-end gap-1">
                        <button
                          onClick={() => setReportSupplier(supplier)}
                          className="rounded p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600"
                          title="Supplier quality report"
                          aria-label={`Supplier quality report for ${supplier.name}`}
                        >
                          <DocumentChartBarIcon className="h-4 w-4" />
                        </button>
                        <button
                          onClick={() => setCloneTarget(supplier)}
                          className="rounded p-1 text-gray-400 hover:bg-indigo-50 hover:text-indigo-600"
                          title="Clone"
                          aria-label={`Clone supplier ${supplier.name}`}
                        >
                          <DocumentDuplicateIcon className="h-4 w-4" />
                        </button>
                        <button
                          onClick={() => setEditing(supplier)}
                          className="rounded p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600"
                          title="Edit"
                        >
                          <PencilSquareIcon className="h-4 w-4" />
                        </button>
                        <button
                          onClick={() => handleDelete(supplier)}
                          disabled={deleteMut.isPending}
                          className="rounded p-1 text-gray-400 hover:bg-red-50 hover:text-red-600 disabled:opacity-50"
                          title="Delete"
                        >
                          <TrashIcon className="h-4 w-4" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
                {suppliers.length === 0 && (
                  <tr>
                    <td colSpan={4} className="px-4 py-8 text-center text-sm text-gray-400">
                      No suppliers found.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </>
      )}

      {(showCreate || editing) && (
        <SupplierFormDialog
          supplier={editing}
          onClose={() => {
            setShowCreate(false);
            setEditing(null);
          }}
        />
      )}
      {cloneTarget && (
        <CloneDialog
          title={`Clone Supplier — ${cloneTarget.name}`}
          label="New Name"
          initialValue={cloneTarget.name}
          onClose={() => setCloneTarget(null)}
          onConfirm={handleClone}
        />
      )}
      {reportSupplier && <SupplierQualityReportDialog supplier={reportSupplier} onClose={() => setReportSupplier(null)} />}
    </div>
  );
}
