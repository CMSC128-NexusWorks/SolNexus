// Lead follow-up suggestions on the dashboard (SNX-75, docs/contracts/lead-follow-up-v1.md "API and dashboard").
// Pure functions, so the rules are tested without rendering.
import type { RowChanges } from "@/lib/api/leads";
import type { Intent, LeadRow, SuggestedAction, WaitingOn } from "@/lib/api/types";
import { manilaDate } from "@/lib/format";

/** Short label and the reason behind each suggestion, in the contract's words. */
export const SUGGESTED_ACTIONS: Record<SuggestedAction, { label: string; why: string }> = {
  demo_upcoming: { label: "Demo coming up", why: "A demo is booked: prepare for it." },
  // SNX-82: the prospect may still want a demo, e.g. after a schedule conflict.
  demo_cancelled: {
    label: "Demo cancelled",
    why: "The prospect's demo was cancelled and nothing was sent since: offer a new time.",
  },
  demo_follow_up: {
    label: "Follow up after the demo",
    why: "The demo has happened and nothing was sent since.",
  },
  reply_owed: { label: "Reply owed", why: "The prospect wrote last and is waiting on SolTech." },
  suggest_close: {
    label: "Consider closing",
    why: "No answer for a long time since SolTech's last message.",
  },
  prospect_quiet: {
    label: "Nudge the prospect",
    why: "No answer for a few days since SolTech's last message.",
  },
};

export const INTENT_LABELS: Record<Intent, string> = {
  demo_booked: "Demo booked",
  email_inquiry: "Email inquiry",
};

export const WAITING_ON_LABELS: Record<WaitingOn, string> = {
  soltech: "Waiting on SolTech",
  prospect: "Waiting on the prospect",
};

/**
 * The audited row edit that accepts a suggestion: only the values that differ from the row, so accepting twice
 * sends nothing. Staff review (and may change) these values before saving.
 */
export function acceptChanges(row: LeadRow, now = new Date()): RowChanges {
  const today = manilaDate(now);
  const proposed: RowChanges = {};
  switch (row.suggested_action) {
    case "demo_upcoming":
      proposed.status_code = "awaiting_demo";
      if (row.next_meeting_at) proposed.next_action_date = manilaDate(row.next_meeting_at);
      break;
    case "demo_cancelled":
    case "demo_follow_up":
    case "prospect_quiet":
      proposed.status_code = "follow_up_needed";
      proposed.next_action_date = today;
      break;
    case "reply_owed":
      proposed.next_action_date = today;
      break;
    case "suggest_close":
      // The prospect stopped answering: accepting closes the lead as lost, no response (gold-analytics-v1.md).
      proposed.status_code = "closed";
      proposed.close_outcome = "lost";
      proposed.lost_reason = "no_response";
      break;
    default:
      break;
  }
  return Object.fromEntries(
    Object.entries(proposed).filter(([field, value]) => row[field as keyof RowChanges] !== value),
  ) as RowChanges;
}

/** The audit reason recorded with an accepted suggestion. */
export function acceptReason(action: SuggestedAction) {
  return `Accepted suggested follow-up: ${SUGGESTED_ACTIONS[action].label}`;
}
