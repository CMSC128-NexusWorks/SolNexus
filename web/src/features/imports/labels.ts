import { ApiError } from "@/lib/api/client";
import type { CandidateBasis } from "@/lib/api/types";

/**
 * Plain-language text for the import API's safe codes (docs/workbook-import.md). The API never sends
 * cell values in reasons or errors, so these strings are all staff ever see about a failed row.
 * Unknown codes fall back to the raw code so a new backend code is visible, not silently dropped.
 */
const REASONS: Record<string, string> = {
  missing_facility: "No clinic name",
  invalid_email: "Email address is not valid",
  value_too_long: "A cell is too long",
  rejected_by_staff: "Rejected by staff",
  rejected_by_staff_earlier: "Rejected by staff in an earlier upload",
};

const WARNINGS: Record<string, string> = {
  unmapped_status: "Status text not recognized, so status was left blank",
  numeric_contact_number: "Phone stored as a number in Excel, so a leading zero may be missing",
  unconfirmed_columns_held: "Extra columns kept aside until SolTech confirms what they mean",
};

const BASES: Record<CandidateBasis, string> = {
  exact_name: "same name",
  similar_name: "similar name",
  shared_email: "same email",
  shared_phone: "same phone",
  prior_import: "imported before",
};

export const reasonLabel = (code: string) => REASONS[code] ?? code;
export const warningLabel = (code: string) => WARNINGS[code] ?? code;
export const basisLabel = (basis: CandidateBasis) => BASES[basis] ?? basis;

/** Upload size limit enforced by the API (MAX_UPLOAD_BYTES); checked here first to skip a wasted upload. */
export const MAX_WORKBOOK_BYTES = 10 * 1024 * 1024;

/** Why an upload was refused, in words staff can act on. Every failure means nothing was imported. */
export function uploadErrorMessage(error: Error): string {
  if (!(error instanceof ApiError))
    return "Couldn't reach SolNexus. Check your connection and try again.";
  switch (error.code) {
    case "unsupported_file_type":
      return "Choose the lead workbook as an .xlsx file.";
    case "invalid_workbook":
      return "This file can't be read as an Excel workbook. It may be damaged, macro-enabled, or not really an .xlsx file.";
    case "workbook_too_large":
      return "The workbook is larger than 10 MB.";
    case "too_many_rows":
      return "The workbook has more than 10,000 filled rows, or data below row 20,000. Delete any stray cells far down the sheets and upload again.";
    case "unsupported_workbook_format": {
      // details name a sheet position or cell, never a value, so they are safe to show.
      const where = error.details.map((d) => d.message ?? d.reason ?? d.field).filter(Boolean);
      return [
        "The workbook layout doesn't match the expected lead sheets.",
        ...where.map((w) => `${w}.`),
      ].join(" ");
    }
  }
  if (error.isUnauthorized) return "Your session expired. Sign in again, then upload the file.";
  return "The upload failed and nothing was imported. Try uploading the file again.";
}

/** Workbook fields as staff know them; "Follow up on" matches the lead row editor. */
const FIELDS: Record<string, string> = {
  clinic_name: "Clinic name",
  contact_person: "Contact person",
  contact_number: "Phone",
  email: "Email",
  status_code: "Status",
  next_action_date: "Follow up on",
  next_step: "Next step",
  calling_notes: "Calling notes",
  person_spoken_to: "Person spoken to",
  region: "Region",
  province: "Province",
  municipality: "Municipality",
  address: "Address",
};
export const fieldLabel = (field: string) => FIELDS[field] ?? field;

/**
 * True when another staff member decided or edited first (SNX-66). The batch is reloaded and the message shown
 * above the review forms, because the form the staff member was filling in may be gone after the reload.
 */
export const isReviewConflict = (error: Error) =>
  error instanceof ApiError &&
  [
    "row_already_decided",
    "review_already_resolved",
    "version_conflict",
    "review_not_resolvable",
  ].includes(error.code);

/** Why a decision or field review was not saved, in words staff can act on. Nothing was saved in every case. */
export function reviewErrorMessage(error: Error): string {
  if (!(error instanceof ApiError))
    return "Couldn't reach SolNexus. Nothing was saved; check your connection and try again.";
  switch (error.code) {
    case "row_already_decided":
      return "Another staff member decided some of these rows first. The import below is reloaded; your decision was not saved.";
    case "review_already_resolved":
      return "Another staff member resolved this field first. The import below is reloaded; your choice was not saved.";
    case "version_conflict":
      return "This clinic was edited after the review opened. The import below is reloaded with its current value; choose again.";
    case "review_not_resolvable":
      return "This field can no longer be resolved here. The import below is reloaded.";
    case "clinic_name_conflict":
      return "The rows spell the clinic name differently. Choose the name to use.";
    case "unknown_clinic":
      return "That clinic no longer exists. Reload the page and choose another.";
    case "rows_not_in_batch":
      return "These rows are not part of this import any more. Reload the page.";
    case "validation_error": {
      // The API's validation details name a field and a rule, never a stored value.
      const why = error.details.map((d) => d.message ?? d.reason).filter(Boolean);
      return why.length
        ? `Not saved: ${why.join("; ")}.`
        : "Not saved: check the values and try again.";
    }
  }
  if (error.isUnauthorized) return "Your session expired. Sign in again; nothing was saved.";
  return "Couldn't save. Nothing was changed; try again.";
}
