import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { decideImportRows, getImport, resolveFieldReview, uploadWorkbook } from "@/lib/api/imports";
import type { FieldReviewResolution, ImportDecisionRequest, ImportResult } from "@/lib/api/types";
import { leadKeys } from "@/features/leads/queries";

export const importKeys = {
  batch: (batchId: string) => ["imports", batchId] as const,
};

/** One import batch. Polls only while the server still reports it as processing. */
export function useImportBatch(batchId: string) {
  return useQuery({
    queryKey: importKeys.batch(batchId),
    queryFn: () => getImport(batchId),
    enabled: Boolean(batchId),
    refetchInterval: (query) => (query.state.data?.state === "processing" ? 2_000 : false),
  });
}

export function useWorkbookUpload() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: uploadWorkbook,
    // An upload can create clinics, so the dashboard tables must not keep serving the old list.
    onSuccess: () => client.invalidateQueries({ queryKey: leadKeys.all }),
  });
}

/**
 * Decide held rows (SNX-66). "Different clinics" is one create_clinic per row, so this takes a list of decisions
 * and sends them in order. Whatever happens, the batch is reloaded: a later request can fail after earlier ones
 * were saved, and a 409 means another staff member changed the batch.
 */
export function useImportDecision(batchId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (decisions: ImportDecisionRequest[]) => {
      let batch: ImportResult | undefined;
      for (const decision of decisions) batch = await decideImportRows(batchId, decision);
      return batch;
    },
    onSuccess: (batch) => {
      if (batch) client.setQueryData(importKeys.batch(batchId), batch);
    },
    // Decisions create or link clinics, so the dashboard tables must refetch too.
    // Reload without awaiting it. A returned promise would hold back mutateAsync until the reload ends, so a
    // decision's "saved" notice could land after a later field review's conflict notice and hide it.
    onSettled: () => {
      void client.invalidateQueries({ queryKey: importKeys.batch(batchId) });
      void client.invalidateQueries({ queryKey: leadKeys.all });
    },
  });
}

/** Resolve one field review (SNX-66). The response is the review alone, so the batch is reloaded for its state. */
export function useFieldReviewResolution(batchId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ reviewId, body }: { reviewId: string; body: FieldReviewResolution }) =>
      resolveFieldReview(reviewId, body),
    // Reload without awaiting it. A returned promise would hold back mutateAsync until the reload ends, so a
    // decision's "saved" notice could land after a later field review's conflict notice and hide it.
    onSettled: () => {
      void client.invalidateQueries({ queryKey: importKeys.batch(batchId) });
      void client.invalidateQueries({ queryKey: leadKeys.all });
    },
  });
}
