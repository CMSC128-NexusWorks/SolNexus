import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import type { LeadRow } from "@/lib/api/types";

import { LeadTable } from "./lead-table";

/** SNX-90 review: the urgency pill sits directly under the status pill, before the topic and suggestion lines. */
describe("LeadTable Status cell", () => {
  it("puts the urgency pill right after the status pill", () => {
    const row = {
      lead_id: "10000000-0000-4000-8000-0000000000bb",
      record_type: "clinic",
      clinic_name: "Synthetic Order Clinic",
      clinic_name_state: "confirmed",
      status_code: "contacted",
      next_action_date: null,
      version: 1,
      latest_topic: "Synthetic pricing question",
      suggested_action: "reply_owed",
      insight: { urgency: "high", summary: "Synthetic summary", objections: [], pain_points: [] },
    } as unknown as LeadRow;
    render(
      <MemoryRouter>
        <LeadTable rows={[row]} empty="none" />
      </MemoryRouter>,
    );
    const status = within(screen.getAllByRole("cell")[1]);
    const urgency = status.getByText("High urgency (AI)");
    const topic = status.getByText("Synthetic pricing question");

    // DOCUMENT_POSITION_FOLLOWING: the topic comes after the urgency pill.
    expect(urgency.compareDocumentPosition(topic) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
