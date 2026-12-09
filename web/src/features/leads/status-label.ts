import {
  CLOSE_OUTCOME_LABELS,
  LOST_REASON_LABELS,
  STATUS_LABELS,
  type LeadRow,
} from "@/lib/api/types";

/**
 * A lead's status as the tables show it. A closed lead says how it ended, "Closed · Won" or "Closed · Lost (reason)",
 * so the closed rows in All leads read like the spreadsheet's finished rows (SNX-83). A clinic closed before outcomes
 * existed has none and reads "Closed".
 */
export function statusLabel(row: LeadRow) {
  if (!row.status_code) return "Unknown";
  if (row.status_code !== "closed" || !row.close_outcome) return STATUS_LABELS[row.status_code];
  const outcome = CLOSE_OUTCOME_LABELS[row.close_outcome];
  return row.close_outcome === "lost" && row.lost_reason
    ? `Closed · ${outcome} (${LOST_REASON_LABELS[row.lost_reason]})`
    : `Closed · ${outcome}`;
}
