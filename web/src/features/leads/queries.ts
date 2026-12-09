import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  closeInquiry,
  confirmClinic,
  getClinicMatches,
  getDueLeads,
  getLead,
  getLeadHistory,
  getLeadMeetings,
  getLeads,
  getNeedsName,
  getPipelineStatus,
  getSuggestedLeads,
  reopenInquiry,
  updateLead,
  type Confirmation,
  type RowChanges,
} from "@/lib/api/leads";
import type { LeadRow, LeadsQuery, StatusCode } from "@/lib/api/types";

// One key family and invalidation policy serves every table, detail view and mutation.
export const leadKeys = {
  all: ["leads"] as const,
  list: (query: LeadsQuery) => ["leads", "list", query] as const,
  due: () => ["leads", "due"] as const,
  needsName: () => ["leads", "needs-name"] as const,
  suggested: () => ["leads", "suggested"] as const,
  detail: (id: string) => ["leads", "detail", id] as const,
  history: (id: string) => ["leads", "history", id] as const,
  meetings: (id: string) => ["leads", "meetings", id] as const,
  clinicMatches: (id: string) => ["leads", "clinic-matches", id] as const,
};
export const pipelineKey = ["pipeline", "status"] as const;

/** Paging is owned by the shared hook; filters create a fresh cursor/cache entry. */
export function useLeads(query: LeadsQuery = {}, enabled = true) {
  return useInfiniteQuery({
    queryKey: leadKeys.list(query),
    enabled,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => getLeads({ ...query, cursor: pageParam }),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
}
export function useDueLeads(enabled = true) {
  return useInfiniteQuery({
    queryKey: leadKeys.due(),
    enabled,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => getDueLeads(pageParam),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
}
export function useNeedsName(enabled = true) {
  return useInfiniteQuery({
    queryKey: leadKeys.needsName(),
    enabled,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => getNeedsName(pageParam),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
}
export function useSuggestedLeads(enabled = true) {
  return useInfiniteQuery({
    queryKey: leadKeys.suggested(),
    enabled,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => getSuggestedLeads(pageParam),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
}
/** A lead's meetings (SNX-74): upcoming first, then the rest, as the API orders them. */
export function useLeadMeetings(id: string) {
  return useInfiniteQuery({
    queryKey: leadKeys.meetings(id),
    enabled: Boolean(id),
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => getLeadMeetings(id, pageParam),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
}
/** Existing clinics an open inquiry may already be; offered before creating a new clinic. */
export function useClinicMatches(inquiryId: string, enabled = true) {
  return useQuery({
    queryKey: leadKeys.clinicMatches(inquiryId),
    queryFn: () => getClinicMatches(inquiryId),
    enabled: enabled && Boolean(inquiryId),
  });
}
export function useLead(id: string) {
  return useQuery({
    queryKey: leadKeys.detail(id),
    queryFn: () => getLead(id),
    enabled: Boolean(id),
  });
}
export function useLeadHistory(id: string) {
  return useInfiniteQuery({
    queryKey: leadKeys.history(id),
    enabled: Boolean(id),
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => getLeadHistory(id, pageParam),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
}
/** Pipeline polling uses its own endpoint; list traffic does not masquerade as pipeline health. */
export function usePipelineStatus() {
  return useQuery({ queryKey: pipelineKey, queryFn: getPipelineStatus, refetchInterval: 60_000 });
}
/** True when an edit closes an inquiry, which PATCH refuses: it goes to the close endpoint instead. */
const closesInquiry = (row: LeadRow, changes: RowChanges) =>
  row.record_type === "inquiry" && changes.status_code === "closed";

export function useLeadUpdate(row: LeadRow, onSaved: () => void) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ changes, reason }: { changes: RowChanges; reason: string }) => {
      // An inquiry is closed as lost through POST /inquiries/{id}/close (gold-analytics-v1.md); other edits in the
      // same draft are dropped because a closed inquiry leaves every open list.
      if (closesInquiry(row, changes)) {
        // Never default the reason: a reason nobody chose would be counted as real in the lost-reason analytics. The
        // row editor blocks a close without one; this guards any other caller.
        if (!changes.lost_reason) throw new Error("Choose why the inquiry was lost");
        await closeInquiry(row, changes.lost_reason, reason);
        return;
      }
      await updateLead(row, changes, reason);
    },
    onSuccess: async () => {
      // A closed inquiry stays a readable lead (SNX-83): refetching shows it closed, in All leads only.
      await client.invalidateQueries({ queryKey: leadKeys.all });
      onSaved();
    },
  });
}
/** What a Reopen form submits: the open status and follow-up date it lands on, and why. */
export interface Reopening {
  status_code: Exclude<StatusCode, "closed">;
  next_action_date: string;
  reason: string;
}
/**
 * Reopen a closed lead (SNX-83). An inquiry has its own endpoint, because PATCH refuses a closed inquiry; a clinic is a
 * row edit to an open status, which the API answers by clearing the close outcome.
 */
export function useLeadReopen(row: LeadRow, onSaved: () => void) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ reason, ...changes }: Reopening) =>
      row.record_type === "inquiry"
        ? reopenInquiry(row, { ...changes, reason })
        : updateLead(row, changes, reason),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: leadKeys.all });
      onSaved();
    },
  });
}
export function useClinicConfirmation(id: string, onConfirmed: (lead: LeadRow) => void) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: Confirmation) => confirmClinic(id, body),
    onSuccess: async (lead) => {
      // A closed inquiry ceases to be a readable lead: evict it before refetching active tables.
      client.removeQueries({ queryKey: leadKeys.detail(id) });
      client.removeQueries({ queryKey: leadKeys.history(id) });
      client.removeQueries({ queryKey: leadKeys.meetings(id) });
      client.removeQueries({ queryKey: leadKeys.clinicMatches(id) });
      onConfirmed(lead);
      await client.invalidateQueries({ queryKey: leadKeys.all });
    },
  });
}
export function useRefreshLeads() {
  const client = useQueryClient();
  return () => client.invalidateQueries({ queryKey: leadKeys.all });
}
