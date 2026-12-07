import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderApp } from "@/test/render";

describe("AI insight on leads (FR-13)", () => {
  it("shows the AI summary on lead detail, labelled as an unverified suggestion", async () => {
    renderApp("/leads/10000000-0000-4000-8000-000000000003");

    const card = (await screen.findByRole("heading", { name: "AI summary" })).closest(
      "[data-slot=card]",
    ) as HTMLElement;
    expect(within(card).getByText("AI suggestion · not staff-verified")).toBeInTheDocument();
    expect(card).toHaveTextContent("worried their provincial internet drops");
    expect(within(card).getByText("Internet reliability")).toBeInTheDocument();
    expect(card).toHaveTextContent("Suggested next step");
    expect(card).toHaveTextContent("gemini (gemini-3.5-flash-lite, instructions v1)");
  });

  it("shows no AI card for a lead without an insight", async () => {
    renderApp("/leads/10000000-0000-4000-8000-000000000001");

    expect(await screen.findByRole("heading", { name: "Harborview Clinic" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "AI summary" })).toBeNull();
  });

  it("marks urgent leads in the tables, in words", async () => {
    renderApp("/?q=Lakeside");
    const all = await screen.findByRole("region", { name: "All leads" });

    expect(await within(all).findByText("High urgency (AI)")).toBeInTheDocument();
  });
});
