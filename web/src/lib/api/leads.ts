import { apiDownload, apiFetch } from "./client";
import type {
  ClinicMatchesPage,
  ClosedInquiry,
  InquiryReopen,
  LostReason,
  HistoryPage,
  LeadRow,
  LeadsPage,
  LeadsQuery,
  MeetingsPage,
  PipelineStatus,
} from "./types";

export function getLeads(query: LeadsQuery = {}) {
  return apiFetch<LeadsPage>("/leads", { query: { ...query } });
}

export type ManualClinic = Pick<LeadRow, "clinic_name"> &
  Partial<
    Pick<
      LeadRow,
      | "contact_person"
      | "contact_number"
      | "email"
      | "status_code"
      | "next_action_date"
      | "discovery_source"
    >
  >;
/** Create an outbound lead; this does not establish any email or calendar identity mapping. */
export const createClinic = (body: ManualClinic) =>
  apiFetch<LeadRow>("/clinics", { method: "POST", body });

export function getDueLeads(cursor?: string, date?: string) {
  return apiFetch<LeadsPage>("/leads/due", { query: { cursor, date } });
}

/** Publication and health come from Airflow's ledger, never from a browser or dbt build timer. */
export const getPipelineStatus = () => apiFetch<PipelineStatus>("/pipeline/status");

/** Detail and writes use the same operational record shown in every dashboard table. */
export const getLead = (id: string) => apiFetch<LeadRow>(`/leads/${id}`);
export const getNeedsName = (cursor?: string) =>
  apiFetch<LeadsPage>("/leads/needs-name", { query: { cursor } });
/** Leads with a suggested follow-up, in the lead follow-up contract's rule order (SNX-75). */
export const getSuggestedLeads = (cursor?: string) =>
  apiFetch<LeadsPage>("/leads/suggested", { query: { cursor } });
export type RowChanges = Partial<
  Pick<
    LeadRow,
    | "clinic_name"
    | "contact_person"
    | "contact_number"
    | "email"
    | "status_code"
    | "close_outcome"
    | "lost_reason"
    | "next_action_date"
    | "next_step"
    | "calling_notes"
    | "person_spoken_to"
    | "region"
    | "province"
    | "municipality"
    | "address"
  >
>;
export const updateLead = (row: LeadRow, changes: RowChanges, reason: string) =>
  apiFetch<LeadRow>(`/${row.record_type === "clinic" ? "clinics" : "inquiries"}/${row.lead_id}`, {
    method: "PATCH",
    body: { ...changes, version: row.version, reason },
  });
/** Close an open inquiry as lost without naming its clinic (gold-analytics-v1.md); PATCH cannot close an inquiry. */
export const closeInquiry = (row: LeadRow, lostReason: LostReason, reason: string) =>
  apiFetch<ClosedInquiry>(`/inquiries/${row.lead_id}/close`, {
    method: "POST",
    body: { version: row.version, lost_reason: lostReason, reason },
  });
/** Reopen an inquiry closed as lost (SNX-83). A closed clinic reopens through `updateLead` with an open status. */
export const reopenInquiry = (row: LeadRow, changes: Omit<InquiryReopen, "version">) =>
  apiFetch<LeadRow>(`/inquiries/${row.lead_id}/reopen`, {
    method: "POST",
    body: { ...changes, version: row.version },
  });
interface ConfirmationBase {
  version: number;
  clinic_name: string;
  clinic_id?: string;
  confirm_source_mapping: true;
  reason: string;
}
/**
 * Exactly one kind of evidence (SNX-74): SolTech's question and the lead's later reply, or the demo booking whose form
 * named the clinic (`booking_event_id` from the inquiry's meetings). The API refuses both or neither.
 */
export type Confirmation = ConfirmationBase &
  (
    | { question_message_id: string; reply_message_id: string; booking_event_id?: never }
    | { booking_event_id: string; question_message_id?: never; reply_message_id?: never }
  );
export const confirmClinic = (id: string, body: Confirmation) =>
  apiFetch<LeadRow>(`/inquiries/${id}/confirm-clinic`, { method: "POST", body });

/**
 * FR-19 snapshot of every current lead the signed-in staff member may see. It takes no search or
 * status filter: the export is the whole list, not the rows on screen.
 */
export const downloadLeadsExport = () => apiDownload("/leads/export");

export function getLeadHistory(clinicId: string, cursor?: string) {
  return apiFetch<HistoryPage>(`/leads/${clinicId}/history`, { query: { cursor } });
}

/** A clinic's or open inquiry's meetings that pass the live identity-link check (SNX-74). */
export function getLeadMeetings(leadId: string, cursor?: string) {
  return apiFetch<MeetingsPage>(`/leads/${leadId}/meetings`, { query: { cursor } });
}

/** Existing clinics an open inquiry may already be, to link rather than duplicate (SNX-74). */
export const getClinicMatches = (inquiryId: string) =>
  apiFetch<ClinicMatchesPage>(`/inquiries/${inquiryId}/clinic-matches`);
