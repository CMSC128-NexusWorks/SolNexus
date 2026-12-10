import { within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderLead } from "@/test/render";

const LAKESIDE = "10000000-0000-4000-8000-000000000003";
// The mock inquiry whose clinic name is unknown and who has an email address.
const UNKNOWN_NAME_INQUIRY = "70000000-0000-4000-8000-000000000001";

/** SNX-81: a lead's details show one header card instead of a one-row table. */
describe("SNX-81 clinic header card", () => {
  it("names the clinic once, in the dialog title", async () => {
    const { dialog } = await renderLead(LAKESIDE);

    expect(within(dialog).getByRole("heading", { name: "Lakeside Diagnostics" })).toBeVisible();
    // The card's title is not a heading, so count the visible text, not heading roles.
    expect(within(dialog).getAllByText("Lakeside Diagnostics")).toHaveLength(1);
  });

  it("keeps Email to ask for an inquiry whose clinic name is unknown", async () => {
    const { dialog } = await renderLead(UNKNOWN_NAME_INQUIRY);

    const ask = await within(dialog).findByRole("link", { name: "Email to ask" });
    expect(ask).toHaveAttribute("href", expect.stringMatching(/^mailto:newlead%40example\.test\?/));
  });
});
