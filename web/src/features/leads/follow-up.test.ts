import { describe, expect, it } from "vitest";

import type { LeadRow } from "@/lib/api/types";

import { acceptChanges, acceptReason } from "./follow-up";

const NOW = new Date("2026-12-02T03:00:00Z"); // 2026-12-02 11:00 in Manila
const row = (changes: Partial<LeadRow>): LeadRow => ({
  lead_id: "lead",
  record_type: "clinic",
  clinic_id: "lead",
  clinic_name: "Synthetic Clinic",
  clinic_name_state: "confirmed",
  status_code: "contacted",
  next_action_date: null,
  version: 1,
  ...changes,
});

describe("accepting a suggested follow-up", () => {
  it("schedules an upcoming demo on its Manila date", () => {
    // 20:00 UTC on 12-09 is already 12-10 in Manila.
    const demo = row({
      suggested_action: "demo_upcoming",
      next_meeting_at: "2026-12-09T20:00:00Z",
    });

    expect(acceptChanges(demo, NOW)).toEqual({
      status_code: "awaiting_demo",
      next_action_date: "2026-12-10",
    });
  });

  it.each([
    ["demo_cancelled", { status_code: "follow_up_needed", next_action_date: "2026-12-02" }],
    ["demo_follow_up", { status_code: "follow_up_needed", next_action_date: "2026-12-02" }],
    ["prospect_quiet", { status_code: "follow_up_needed", next_action_date: "2026-12-02" }],
    ["reply_owed", { next_action_date: "2026-12-02" }],
    ["suggest_close", { status_code: "closed", close_outcome: "lost", lost_reason: "no_response" }],
  ] as const)("proposes the contract's edit for %s", (action, expected) => {
    expect(acceptChanges(row({ suggested_action: action }), NOW)).toEqual(expected);
  });

  it("sends only what differs, so accepting twice sends nothing", () => {
    const done = row({
      suggested_action: "prospect_quiet",
      status_code: "follow_up_needed",
      next_action_date: "2026-12-02",
    });

    expect(acceptChanges(done, NOW)).toEqual({});
  });

  it("records the suggestion in the audit reason", () => {
    expect(acceptReason("reply_owed")).toBe("Accepted suggested follow-up: Reply owed");
  });
});
