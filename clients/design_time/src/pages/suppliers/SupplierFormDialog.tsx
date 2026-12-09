import { useEffect } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { Dialog, DialogPanel, DialogTitle } from "@headlessui/react";
import { XMarkIcon } from "@heroicons/react/24/outline";
import { useCreateSupplier, useUpdateSupplier } from "../../hooks/useMaterial";
import type { Supplier } from "../../types";

const supplierSchema = z.object({
  name: z.string().trim().min(1, "Name is required").max(255),
  description: z.string().nullable().optional(),
});

type SupplierFormData = z.infer<typeof supplierSchema>;

interface Props {
  supplier: Supplier | null;
  onClose: () => void;
}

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

export default function SupplierFormDialog({ supplier, onClose }: Props) {
  const isEdit = supplier !== null;
  const createMut = useCreateSupplier();
  const updateMut = useUpdateSupplier();
  const {
    register,
    handleSubmit,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<SupplierFormData>({
    resolver: zodResolver(supplierSchema),
    defaultValues: { name: "", description: "" },
  });

  useEffect(() => {
    if (supplier) {
      reset({
        name: supplier.name,
        description: supplier.description ?? "",
      });
    }
  }, [supplier, reset]);

  const onSubmit = async (data: SupplierFormData) => {
    const payload = {
      name: data.name,
      description: data.description || null,
    };
    try {
      if (supplier) {
        await updateMut.mutateAsync({ id: supplier.id, ...payload });
      } else {
        await createMut.mutateAsync(payload);
      }
      onClose();
    } catch {
      // The mutation error is rendered below.
    }
  };

  const mutationError = createMut.error || updateMut.error;

  return (
    <Dialog open onClose={onClose} className="relative z-50">
      <div className="fixed inset-0 bg-black/30" aria-hidden="true" />
      <div className="fixed inset-0 flex items-center justify-center overflow-y-auto p-4">
        <DialogPanel className="my-4 w-full max-w-lg rounded-xl bg-white p-6 shadow-xl">
          <div className="mb-4 flex items-center justify-between">
            <DialogTitle className="text-lg font-semibold text-gray-900">
              {isEdit ? "Edit Supplier" : "New Supplier"}
            </DialogTitle>
            <button
              type="button"
              onClick={onClose}
              className="rounded p-1 text-gray-400 hover:text-gray-600"
              aria-label="Close"
            >
              <XMarkIcon className="h-5 w-5" />
            </button>
          </div>

          {mutationError && (
            <div className="mb-4 rounded-md bg-red-50 p-3 text-sm text-red-700">
              {errorMessage(mutationError)}
            </div>
          )}

          <form onSubmit={handleSubmit(onSubmit)} className="space-y-4">
            <div>
              <label className="block text-sm font-medium text-gray-700">
                Name
              </label>
              <input
                {...register("name")}
                autoFocus
                className="mt-1 block w-full rounded-md border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
              />
              {errors.name && (
                <p className="mt-1 text-xs text-red-600">
                  {errors.name.message}
                </p>
              )}
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700">
                Description <span className="text-gray-400">(optional)</span>
              </label>
              <textarea
                {...register("description")}
                rows={3}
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
                disabled={isSubmitting}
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
