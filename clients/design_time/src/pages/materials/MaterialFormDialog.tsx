/**
 * Material Create / Edit dialog — modal form with Zod validation.
 */

import { useEffect, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { Dialog, DialogPanel, DialogTitle } from "@headlessui/react";
import { XMarkIcon } from "@heroicons/react/24/outline";
import {
  useCreateMaterial,
  useSuppliers,
  useUpdateMaterial,
} from "../../hooks/useMaterial";
import { useUoMs } from "../../hooks/useUoM";
import type { Material } from "../../types";
import { UOM_TYPES, UOM_TYPE_LABELS } from "../../types";

const materialSchema = z.object({
  name: z.string().min(1, "Name is required").max(255),
  code: z
    .string()
    .min(1, "Code is required")
    .max(50)
    .refine((s) => !s.includes(" "), "Code must not contain spaces"),
  description: z.string().nullable().optional(),
  material_type: z.enum(["raw", "intermediate", "finished"]),
  uom_id: z.string().min(1, "UoM is required"),
  shelf_life_days: z.coerce.number().int().positive().nullable().optional(),
  tracking: z.enum(["lot", "unit"]),
  supplier_ids: z.array(z.string()),
  preferred_supplier_id: z.string(),
});

type MaterialFormData = z.infer<typeof materialSchema>;
const EMPTY_SUPPLIER_IDS: string[] = [];

interface Props {
  material: Material | null;
  onClose: () => void;
}

export default function MaterialFormDialog({ material, onClose }: Props) {
  const isEdit = !!material;
  const createMut = useCreateMaterial();
  const updateMut = useUpdateMaterial();
  const [uomTypeFilter, setUomTypeFilter] = useState("");

  const { data: uomData } = useUoMs();
  const nonRateUoMs = (uomData?.data ?? []).filter((u) => u.uom_type !== "rate");
  const {
    data: supplierData,
    isLoading: suppliersLoading,
    error: suppliersError,
  } = useSuppliers();
  const suppliers = supplierData?.data ?? [];

  const {
    register,
    handleSubmit,
    reset,
    control,
    setValue,
    formState: { errors, isSubmitting },
  } = useForm<MaterialFormData>({
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    resolver: zodResolver(materialSchema) as any,
    defaultValues: {
      name: "",
      code: "",
      description: "",
      material_type: "raw",
      uom_id: "",
      shelf_life_days: null,
      tracking: "lot",
      supplier_ids: [],
      preferred_supplier_id: "",
    },
  });

  const selectedSupplierIds = useWatch({
    control,
    name: "supplier_ids",
  }) ?? EMPTY_SUPPLIER_IDS;
  const preferredSupplierId = useWatch({
    control,
    name: "preferred_supplier_id",
  });
  const selectedUomId = useWatch({ control, name: "uom_id" });
  const filteredUoMs = uomTypeFilter
    ? nonRateUoMs.filter((u) => u.uom_type === uomTypeFilter)
    : nonRateUoMs;
  const selectedOutsideFilter = uomTypeFilter
    ? nonRateUoMs.find((u) => u.id === selectedUomId && u.uom_type !== uomTypeFilter)
    : undefined;

  useEffect(() => {
    if (material) {
      reset({
        name: material.name,
        code: material.code,
        description: material.description ?? "",
        material_type: material.material_type as
          | "raw"
          | "intermediate"
          | "finished",
        uom_id: material.uom_id,
        shelf_life_days: material.shelf_life_days,
        tracking: material.tracking ?? "lot",
        supplier_ids: material.supplier_ids ?? [],
        preferred_supplier_id: material.preferred_supplier_id ?? "",
      });
    }
  }, [material, reset]);

  useEffect(() => {
    if (
      preferredSupplierId
      && !selectedSupplierIds.includes(preferredSupplierId)
    ) {
      setValue("preferred_supplier_id", "");
    }
  }, [preferredSupplierId, selectedSupplierIds, setValue]);

  const onSubmit = async (data: MaterialFormData) => {
    const payload = {
      ...data,
      preferred_supplier_id: data.preferred_supplier_id || null,
    };
    try {
      if (isEdit) {
        await updateMut.mutateAsync({ id: material!.id, ...payload });
      } else {
        await createMut.mutateAsync(payload);
      }
      onClose();
    } catch {
      // Error shown by mutation state
    }
  };

  const mutError = createMut.error || updateMut.error;

  return (
    <Dialog open onClose={onClose} className="relative z-50">
      <div className="fixed inset-0 bg-black/30" aria-hidden="true" />
      <div className="fixed inset-0 flex items-center justify-center overflow-y-auto p-4">
        <DialogPanel className="my-4 max-h-[calc(100vh-2rem)] w-full max-w-lg overflow-y-auto rounded-xl bg-white p-6 shadow-xl">
          <div className="flex items-center justify-between mb-4">
            <DialogTitle className="text-lg font-semibold text-gray-900">
              {isEdit ? "Edit Material" : "New Material"}
            </DialogTitle>
            <button
              onClick={onClose}
              className="rounded p-1 text-gray-400 hover:text-gray-600"
            >
              <XMarkIcon className="h-5 w-5" />
            </button>
          </div>

          {mutError && (
            <div className="mb-4 rounded-md bg-red-50 p-3 text-sm text-red-700">
              {(mutError as { response?: { data?: { detail?: string } } })
                ?.response?.data?.detail ?? "An error occurred"}
            </div>
          )}

          <form onSubmit={handleSubmit(onSubmit)} className="space-y-4">
            {suppliersError && (
              <div className="rounded-md bg-red-50 p-3 text-sm text-red-700">
                Failed to load suppliers. Material changes are disabled to
                prevent overwriting supplier relationships.
              </div>
            )}
            <div className="grid grid-cols-2 gap-4">
              <div>
                <label className="block text-sm font-medium text-gray-700">
                  Code
                </label>
                <input
                  {...register("code")}
                  className="mt-1 block w-full rounded-md border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
                  placeholder="MAT-001"
                />
                {errors.code && (
                  <p className="mt-1 text-xs text-red-600">
                    {errors.code.message}
                  </p>
                )}
              </div>
              <div>
                <label className="block text-sm font-medium text-gray-700">
                  Type
                </label>
                <select
                  {...register("material_type")}
                  className="mt-1 block w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
                >
                  <option value="raw">Raw</option>
                  <option value="intermediate">Intermediate</option>
                  <option value="finished">Finished</option>
                </select>
              </div>
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700">
                Name
              </label>
              <input
                {...register("name")}
                className="mt-1 block w-full rounded-md border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
                placeholder="Aluminum Ingot"
              />
              {errors.name && (
                <p className="mt-1 text-xs text-red-600">
                  {errors.name.message}
                </p>
              )}
            </div>

            <div className="grid grid-cols-2 gap-4">
              <div>
                <label htmlFor="material-uom-type" className="block text-sm font-medium text-gray-700">
                  Filter UoM by type
                </label>
                <select
                  id="material-uom-type"
                  value={uomTypeFilter}
                  onChange={(e) => setUomTypeFilter(e.target.value)}
                  className="mt-1 block w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
                >
                  <option value="">All types</option>
                  {UOM_TYPES.map((type) => (
                    <option key={type} value={type}>{UOM_TYPE_LABELS[type]}</option>
                  ))}
                </select>
                <label htmlFor="material-uom" className="mt-2 block text-sm font-medium text-gray-700">
                  UoM
                </label>
                <select
                  id="material-uom"
                  {...register("uom_id")}
                  value={selectedUomId ?? ""}
                  className="mt-1 block w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
                >
                  <option value="">— Select —</option>
                  {selectedOutsideFilter && (
                    <option value={selectedOutsideFilter.id}>
                      {selectedOutsideFilter.symbol} — {selectedOutsideFilter.name} (current selection)
                    </option>
                  )}
                  {filteredUoMs.map((u) => (
                    <option key={u.id} value={u.id}>
                      {u.symbol} — {u.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-sm font-medium text-gray-700">
                  Shelf Life (days){" "}
                  <span className="text-gray-400">(opt)</span>
                </label>
                <input
                  type="number"
                  {...register("shelf_life_days")}
                  className="mt-1 block w-full rounded-md border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
                />
              </div>
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700">
                Tracking
              </label>
              <select
                {...register("tracking")}
                aria-label="Tracking"
                className="mt-1 block w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
              >
                <option value="lot">Lot (quantity per lot)</option>
                <option value="unit">Unit (serial number, qty 1)</option>
              </select>
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700">
                Suppliers
              </label>
              <div className="mt-1 max-h-32 space-y-1 overflow-y-auto rounded-md border border-gray-300 p-2">
                {suppliersLoading ? (
                  <p className="text-sm text-gray-500">Loading suppliers…</p>
                ) : suppliers.length === 0 ? (
                  <p className="text-sm text-gray-500">
                    No suppliers yet. Add suppliers from the Suppliers page.
                  </p>
                ) : (
                  suppliers.map((supplier) => (
                    <label
                      key={supplier.id}
                      className="flex items-center gap-2 text-sm text-gray-700"
                    >
                      <input
                        type="checkbox"
                        value={supplier.id}
                        {...register("supplier_ids")}
                        className="rounded border-gray-300 text-indigo-600 focus:ring-indigo-500"
                      />
                      {supplier.name}
                    </label>
                  ))
                )}
              </div>
              {errors.supplier_ids && (
                <p className="mt-1 text-xs text-red-600">
                  {errors.supplier_ids.message}
                </p>
              )}
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700">
                Preferred Supplier
              </label>
              <select
                {...register("preferred_supplier_id")}
                disabled={selectedSupplierIds.length === 0}
                className="mt-1 block w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 disabled:bg-gray-100"
              >
                <option value="">No preferred supplier</option>
                {suppliers
                  .filter((supplier) => selectedSupplierIds.includes(supplier.id))
                  .map((supplier) => (
                    <option key={supplier.id} value={supplier.id}>
                      {supplier.name}
                    </option>
                  ))}
              </select>
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700">
                Description{" "}
                <span className="text-gray-400">(optional)</span>
              </label>
              <textarea
                {...register("description")}
                rows={2}
                className="mt-1 block w-full rounded-md border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={onClose}
                className="rounded-md border border-gray-300 bg-white px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={isSubmitting || suppliersLoading || Boolean(suppliersError)}
                className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white shadow-sm hover:bg-indigo-500 disabled:opacity-50"
              >
                {isSubmitting ? "Saving…" : isEdit ? "Update" : "Create"}
              </button>
            </div>
          </form>
        </DialogPanel>
      </div>
    </Dialog>
  );
}
