/**
 * Equipment Class List Page — CRUD for ISA-95 Equipment Classes.
 */

import { useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  PlusIcon,
  PencilSquareIcon,
  TrashIcon,
  WrenchScrewdriverIcon,
  DocumentDuplicateIcon,
} from "@heroicons/react/24/outline";
import {
  useEquipmentClasses,
  useDeleteEquipmentClass,
  useCreateEquipmentClass,
} from "../../hooks/usePhysicalModel";
import type { EquipmentClass } from "../../types";
import EquipmentClassFormDialog from "./EquipmentClassFormDialog";
import CloneDialog from "../../components/CloneDialog";

export default function EquipmentClassListPage() {
  const navigate = useNavigate();
  const { data, isLoading, error } = useEquipmentClasses();
  const deleteMut = useDeleteEquipmentClass();
  const createMut = useCreateEquipmentClass();

  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<EquipmentClass | null>(null);
  const [cloneTarget, setCloneTarget] = useState<EquipmentClass | null>(null);
  const [search, setSearch] = useState("");

  const classes = data?.data ?? [];
  const filtered = classes.filter((ec) => {
    const query = search.toLowerCase();
    return ec.name.toLowerCase().includes(query) || ec.code.toLowerCase().includes(query);
  });

  function handleEdit(ec: EquipmentClass) {
    setEditing(ec);
    setFormOpen(true);
  }

  function handleDelete(ec: EquipmentClass) {
    if (!confirm(`Delete equipment class "${ec.name}"?`)) return;
    deleteMut.mutate(ec.id);
  }

  async function handleClone(newCode: string) {
    const ec = cloneTarget!;
    await createMut.mutateAsync({
      name: ec.name,
      code: newCode,
      description: ec.description,
    });
    setCloneTarget(null);
  }

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Equipment Classes</h1>
          <p className="text-sm text-gray-500 mt-1">ISA-95 Part 2 equipment classifications</p>
        </div>
        <button
          onClick={() => { setEditing(null); setFormOpen(true); }}
          className="inline-flex items-center gap-1.5 rounded-md bg-indigo-600 px-3 py-2 text-sm font-medium text-white shadow-sm hover:bg-indigo-500 transition-colors"
        >
          <PlusIcon className="h-4 w-4" /> New Class
        </button>
      </div>

      {/* Search */}
      <div className="flex items-center gap-3">
        <input
          type="text"
          placeholder="Search by name or code…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="rounded-md border border-gray-300 bg-white px-3 py-1.5 text-sm text-gray-700 shadow-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 w-64"
        />
        <span className="text-xs text-gray-400">
          {filtered.length} class{filtered.length !== 1 ? "es" : ""}
        </span>
      </div>

      {isLoading && <p className="text-sm text-gray-500">Loading equipment classes…</p>}
      {error && (
        <div className="rounded-md bg-red-50 p-3 text-sm text-red-700">
          Error loading equipment classes.
        </div>
      )}

      {/* Table */}
      {!isLoading && !error && (
        <div className="overflow-x-auto rounded-lg border border-gray-200 shadow-sm">
          <table className="min-w-full divide-y divide-gray-200">
            <thead className="bg-gray-50">
              <tr>
                <th className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">Code</th>
                <th className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">Name</th>
                <th className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wider text-gray-500">Description</th>
                <th className="px-4 py-3 text-center text-xs font-semibold uppercase tracking-wider text-gray-500">Active</th>
                <th className="px-4 py-3 text-right text-xs font-semibold uppercase tracking-wider text-gray-500">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100 bg-white">
              {filtered.map((ec) => (
                <tr key={ec.id} className="hover:bg-gray-50 transition-colors">
                  <td className="px-4 py-2.5 text-sm font-mono font-medium text-gray-900">{ec.code}</td>
                  <td className="px-4 py-2.5 text-sm text-gray-700">{ec.name}</td>
                  <td className="px-4 py-2.5 text-sm text-gray-500 max-w-xs truncate">{ec.description ?? "—"}</td>
                  <td className="px-4 py-2.5 text-center">
                    {ec.is_active ? (
                      <span className="text-xs text-green-600 font-medium">✓</span>
                    ) : (
                      <span className="text-xs text-gray-300">—</span>
                    )}
                  </td>
                  <td className="px-4 py-2.5 text-right">
                    <div className="flex items-center justify-end gap-1">
                      <button
                        onClick={() => navigate(`/equipment-classes/${ec.id}`)}
                        title="Properties"
                        className="rounded p-1 text-gray-400 hover:bg-indigo-50 hover:text-indigo-600 transition-colors"
                      >
                        <WrenchScrewdriverIcon className="h-4 w-4" />
                      </button>
                      <button
                        onClick={() => setCloneTarget(ec)}
                        title="Clone"
                        className="rounded p-1 text-gray-400 hover:bg-indigo-50 hover:text-indigo-600 transition-colors"
                      >
                        <DocumentDuplicateIcon className="h-4 w-4" />
                      </button>
                      <button
                        onClick={() => handleEdit(ec)}
                        title="Edit"
                        className="rounded p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-600 transition-colors"
                      >
                        <PencilSquareIcon className="h-4 w-4" />
                      </button>
                      <button
                        onClick={() => handleDelete(ec)}
                        title="Delete"
                        className="rounded p-1 text-gray-400 hover:bg-red-50 hover:text-red-600 transition-colors"
                      >
                        <TrashIcon className="h-4 w-4" />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
              {filtered.length === 0 && (
                <tr>
                  <td colSpan={5} className="px-4 py-8 text-center text-sm text-gray-400">
                    {classes.length === 0
                      ? "No equipment classes defined. Create one to get started."
                      : "No equipment classes found."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {/* Form dialog */}
      {formOpen && (
        <EquipmentClassFormDialog
          existing={editing}
          onClose={() => { setFormOpen(false); setEditing(null); }}
        />
      )}

      {/* Clone dialog */}
      {cloneTarget && (
        <CloneDialog
          title={`Clone Equipment Class — ${cloneTarget.code}`}
          label="New Code"
          initialValue={cloneTarget.code}
          onClose={() => setCloneTarget(null)}
          onConfirm={handleClone}
        />
      )}
    </div>
  );
}
