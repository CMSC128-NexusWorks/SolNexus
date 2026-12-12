import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http } from "msw";
import { beforeAll, describe, expect, it } from "vitest";

import { server } from "@/mocks/server";
import { renderApp, renderLead } from "@/test/render";

// Radix Select uses pointer capture and scrollIntoView, which jsdom lacks; real browsers have both.
beforeAll(() => {
  Element.prototype.hasPointerCapture ??= () => false;
  Element.prototype.releasePointerCapture ??= () => {};
  Element.prototype.scrollIntoView ??= () => {};
});

async function choose(form: HTMLElement, label: string, option: string) {
  await userEvent.click(within(form).getByRole("combobox", { name: label }));
  await userEvent.click(await screen.findByRole("option", { name: option }));
}

describe("AI insight on leads (FR-13)", () => {
  it("shows the AI summary on lead detail, labelled as an unverified suggestion", async () => {
    const { dialog } = await renderLead("10000000-0000-4000-8000-000000000003");

    const card = (await within(dialog).findByRole("heading", { name: "AI summary" })).closest(
      "[data-slot=card]",
    ) as HTMLElement;
    expect(within(card).getByText("AI suggestion · not staff-verified")).toBeInTheDocument();
    expect(card).toHaveTextContent("worried their provincial internet drops");
    expect(within(card).getByText("Internet reliability")).toBeInTheDocument();
    expect(card).toHaveTextContent("Suggested next step");
    expect(card).toHaveTextContent("gemini (gemini-3.5-flash-lite, instructions v1)");
  });

  it("shows no AI card for a lead without an insight", async () => {
    const { dialog } = await renderLead("10000000-0000-4000-8000-000000000001");

    expect(within(dialog).getByRole("heading", { name: "Harborview Clinic" })).toBeVisible();
    expect(within(dialog).queryByRole("heading", { name: "AI summary" })).toBeNull();
  });

  it("marks urgent leads in the tables, in words", async () => {
    renderApp("/?q=Lakeside");
    const all = await screen.findByRole("region", { name: "All leads" });

    expect(await within(all).findByText("High urgency (AI)")).toBeInTheDocument();
  });

  // SNX-90: in Suggested follow-ups the pill sat in the clinic cell, inline beside "Clinic name unknown". It belongs in
  // the second column (Suggestion here, Status elsewhere), the same place in every table.
  it("puts the urgency pill in the Suggestion column", async () => {
    renderApp("/");
    const suggested = await screen.findByRole("region", { name: "Suggested follow-ups" });
    const pill = await within(suggested).findByText("Medium urgency (AI)");
    const row = pill.closest("tr") as HTMLElement;
    const cells = within(row).getAllByRole("cell");

    expect(cells[1]).toContainElement(pill);
    expect(cells[0]).not.toContainElement(pill);
  });
});

describe("closing a clinic records an outcome (D3)", () => {
  it("asks won or lost, then why it was lost, and sends both", async () => {
    const sent: unknown[] = [];
    server.use(
      http.patch("*/api/v1/clinics/:id", async ({ request }) => {
        sent.push(await request.clone().json());
        // No response: the mock API's own handler answers.
      }),
    );
    renderApp("/?q=Harborview");
    const all = await screen.findByRole("region", { name: "All leads" });
    await userEvent.click(await within(all).findByRole("button", { name: "Edit row" }));
    const form = screen.getByRole("form", { name: "Edit Harborview Clinic" });
    expect(within(form).queryByRole("combobox", { name: "Outcome" })).toBeNull();

    await choose(form, "Status", "Closed");
    await choose(form, "Outcome", "Lost");
    await choose(form, "Lost reason", "Price");
    await userEvent.click(within(form).getByRole("button", { name: "Save row" }));

    await screen.findByRole("region", { name: "All leads" });
    expect(sent).toEqual([
      expect.objectContaining({
        status_code: "closed",
        close_outcome: "lost",
        lost_reason: "price",
      }),
    ]);
  });

  it("drops the outcome again when the status moves away from closed", async () => {
    renderApp("/?q=Harborview");
    const all = await screen.findByRole("region", { name: "All leads" });
    await userEvent.click(await within(all).findByRole("button", { name: "Edit row" }));
    const form = screen.getByRole("form", { name: "Edit Harborview Clinic" });

    await choose(form, "Status", "Closed");
    await choose(form, "Outcome", "Won");
    expect(within(form).queryByRole("combobox", { name: "Lost reason" })).toBeNull();
    await choose(form, "Status", "Contacted");

    expect(within(form).queryByRole("combobox", { name: "Outcome" })).toBeNull();
  });

  it("does not close a clinic until won or lost is chosen", async () => {
    const sent: unknown[] = [];
    server.use(
      http.patch("*/api/v1/clinics/:id", async ({ request }) => {
        sent.push(await request.clone().json());
      }),
    );
    renderApp("/?q=Harborview");
    const all = await screen.findByRole("region", { name: "All leads" });
    await userEvent.click(await within(all).findByRole("button", { name: "Edit row" }));
    const form = screen.getByRole("form", { name: "Edit Harborview Clinic" });

    await choose(form, "Status", "Closed");
    await userEvent.click(within(form).getByRole("button", { name: "Save row" }));

    // The message is tied to the select (aria-describedby), not only shown near it.
    const outcome = within(form).getByRole("combobox", { name: "Outcome" });
    expect(outcome).toHaveAccessibleDescription("Choose won or lost");
    expect(outcome).toHaveAttribute("aria-invalid", "true");
    expect(sent).toEqual([]);
  });

  it("never invents a lost reason when an inquiry is closed without one", async () => {
    const sent: unknown[] = [];
    server.use(
      http.post("*/api/v1/inquiries/:id/close", async ({ request }) => {
        sent.push(await request.clone().json());
      }),
    );
    renderApp("/?q=newlead");
    const all = await screen.findByRole("region", { name: "All leads" });
    await userEvent.click(await within(all).findByRole("button", { name: "Edit row" }));
    const form = screen.getByRole("form", { name: "Edit inquiry" });

    await choose(form, "Status", "Closed");
    await userEvent.click(within(form).getByRole("button", { name: "Save row" }));

    // Blocked: the reason is unanswered, and "No response" is not silently filled in.
    expect(within(form).getByRole("combobox", { name: "Lost reason" })).toHaveAccessibleDescription(
      "Choose why the lead was lost",
    );
    expect(sent).toEqual([]);

    await choose(form, "Lost reason", "Price");
    expect(within(form).queryByText("Choose why the lead was lost")).toBeNull();
    await userEvent.click(within(form).getByRole("button", { name: "Save row" }));

    await screen.findByRole("region", { name: "All leads" });
    expect(sent).toEqual([expect.objectContaining({ lost_reason: "price" })]);
  });

  it("explains that an inquiry closes as lost and asks only why", async () => {
    renderApp("/?q=newlead");
    const all = await screen.findByRole("region", { name: "All leads" });
    await userEvent.click(await within(all).findByRole("button", { name: "Edit row" }));
    const form = screen.getByRole("form", { name: "Edit inquiry" });

    await choose(form, "Status", "Closed");

    expect(within(form).getByText(/An inquiry closes as lost/)).toBeInTheDocument();
    expect(within(form).queryByRole("combobox", { name: "Outcome" })).toBeNull();
    expect(within(form).getByRole("combobox", { name: "Lost reason" })).toBeInTheDocument();
  });
});
