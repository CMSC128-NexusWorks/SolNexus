import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderApp } from "@/test/render";

const LAKESIDE = "10000000-0000-4000-8000-000000000003";
// The mock inquiry whose clinic name is unknown and who has an email address.
const UNKNOWN_NAME_INQUIRY = "70000000-0000-4000-8000-000000000001";

/** SNX-81: the clinic page shows one header card instead of a one-row table. */
describe("SNX-81 clinic header card", () => {
  it("names the clinic once, in the page heading", async () => {
    renderApp(`/leads/${LAKESIDE}`);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Lakeside Diagnostics" }),
    ).toBeInTheDocument();
    // The card's title is not a heading, so count the visible text, not heading roles.
    expect(screen.getAllByText("Lakeside Diagnostics")).toHaveLength(1);
  });

  it("keeps Email to ask for an inquiry whose clinic name is unknown", async () => {
    renderApp(`/leads/${UNKNOWN_NAME_INQUIRY}`);

    const ask = await screen.findByRole("link", { name: "Email to ask" });
    expect(ask).toHaveAttribute("href", expect.stringMatching(/^mailto:newlead%40example\.test\?/));
  });
});
