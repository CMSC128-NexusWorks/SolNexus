import { apiFetch } from "./client";
import type {
  FieldReview,
  FieldReviewResolution,
  ImportAccepted,
  ImportDecisionRequest,
  ImportResult,
} from "./types";

/**
 * Upload the legacy lead workbook (FR-02, SNX-28). The server imports it before answering 202, so the
 * returned batch is already final; read its rows with getImport. Re-uploading an identical file
 * returns the earlier batch with replayed: true and writes nothing.
 */
export function uploadWorkbook(file: File) {
  const form = new FormData();
  form.append("file", file);
  return apiFetch<ImportAccepted>("/imports", { method: "POST", body: form });
}

export const getImport = (batchId: string) => apiFetch<ImportResult>(`/imports/${batchId}`);

/**
 * Decide needs_review rows of one batch (SNX-66, docs/workbook-import.md "Staff review"). Answers the whole
 * reloaded batch. 409 row_already_decided means another staff member decided first.
 */
export const decideImportRows = (batchId: string, body: ImportDecisionRequest) =>
  apiFetch<ImportResult>(`/imports/${batchId}/decisions`, { method: "POST", body });

/**
 * Resolve one field review as an audited row edit. Answers only the review, so reload the batch for its new
 * state. 409 review_already_resolved or version_conflict means someone else got there first.
 */
export const resolveFieldReview = (reviewId: string, body: FieldReviewResolution) =>
  apiFetch<FieldReview>(`/imports/field-reviews/${reviewId}/resolve`, { method: "POST", body });
