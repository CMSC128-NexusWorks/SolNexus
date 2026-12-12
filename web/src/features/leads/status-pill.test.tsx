import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { LeadRow } from "@/lib/api/types";

import { StatusPill } from "./status-pill";

/** Only the fields the pill reads; everything else on a lead row is irrelevant to it. */
function lead(fields: Partial<LeadRow>): LeadRow {
  return { status_code: null, ...fields } as LeadRow;
}

/** SNX-88: status reads at a glance (colour and icon) and still in words, so colour is never the only signal. */
describe("StatusPill", () => {
  it("labels each status in words", () => {
    render(<StatusPill row={lead({ status_code: "contacted" })} />);
    const pill = screen.getByText("Contacted");
    expect(pill.closest("[data-status]")).toHaveAttribute("data-status", "contacted");
  });

  it("labels a lost lead with its reason", () => {
    render(
      <StatusPill
        row={lead({ status_code: "closed", close_outcome: "lost", lost_reason: "no_response" })}
      />,
    );
    const pill = screen.getByText("Closed · Lost (No response)");
    expect(pill.closest("[data-status]")).toHaveAttribute("data-status", "closed-lost");
  });

  it("labels a won lead", () => {
    render(<StatusPill row={lead({ status_code: "closed", close_outcome: "won" })} />);
    const pill = screen.getByText("Closed · Won");
    expect(pill.closest("[data-status]")).toHaveAttribute("data-status", "closed-won");
  });

  it("shows Unknown for a lead without a status", () => {
    render(<StatusPill row={lead({ status_code: null })} />);
    const pill = screen.getByText("Unknown").closest("[data-status]");
    expect(pill).toHaveAttribute("data-status", "unknown");
    expect(pill?.querySelector("svg")).toBeNull();
  });
});
