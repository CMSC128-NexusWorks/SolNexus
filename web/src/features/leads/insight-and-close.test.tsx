import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http } from "msw";
import { beforeAll, describe, expect, it } from "vitest";

import { server } from "@/mocks/server";
import { renderApp } from "@/test/render";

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
