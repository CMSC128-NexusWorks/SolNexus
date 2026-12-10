import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http } from "msw";
import { describe, expect, it } from "vitest";

import { businessDate, CLOSED_INQUIRY_ID, MOCK_LEADS } from "@/mocks/data";
import { server } from "@/mocks/server";
import { renderApp, renderLead } from "@/test/render";

const MEADOW = "10000000-0000-4000-8000-000000000005";
const OPEN_EMAIL_INQUIRY = "70000000-0000-4000-8000-000000000001";

/** The table row (tr) that holds a piece of text, for asserting on that row only. */
function rowWith(region: HTMLElement, text: string) {
  const row = within(region).getByText(text).closest("tr");
  if (!row) throw new Error(`no row with ${text}`);
  return row;
}

/** Record the body of every reopen-related write; the mock API's own handlers still answer. */
function recordWrites() {
  const sent: { method: string; path: string; body: unknown }[] = [];
  server.use(
    http.all("*/api/v1/:kind/:id*", async ({ request }) => {
      if (request.method === "GET") return;
      sent.push({
        method: request.method,
        path: new URL(request.url).pathname,
        body: await request.clone().json(),
      });
    }),
  );
  return sent;
}

/** SNX-83: closed leads stay in All leads, read-only for inquiries, and every one can be reopened. */
describe("SNX-83 closed leads", () => {
  it("lists a lost inquiry under Closed with its reason, read-only apart from Reopen", async () => {
    renderApp("/?status=closed");
    const all = await screen.findByRole("region", { name: "All leads" });
    await within(all).findByText("quietlead@example.test");

    const row = rowWith(all, "quietlead@example.test");
    expect(within(row).getByText("Closed · Lost (No response)")).toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Reopen" })).toBeInTheDocument();
    expect(within(row).queryByRole("button", { name: "Edit row" })).toBeNull();
    expect(within(row).queryByText("Email to ask")).toBeNull();
    // Open work only: it is not waiting for a clinic name.
    const needs = await screen.findByRole("region", { name: "Needs clinic name" });
    await within(needs).findByText("newlead@example.test");
    expect(within(needs).queryByText("quietlead@example.test")).toBeNull();
  });

  it("reopens a closed inquiry onto Due today with the reviewed status and date", async () => {
    const sent = recordWrites();
    const user = userEvent.setup();
    renderApp("/?status=closed");
    const all = await screen.findByRole("region", { name: "All leads" });
    await within(all).findByText("quietlead@example.test");

    await user.click(
      within(rowWith(all, "quietlead@example.test")).getByRole("button", { name: "Reopen" }),
    );
    const form = screen.getByRole("form", { name: "Reopen Clinic name unknown" });
    expect(within(form).getByLabelText("Follow up on")).toHaveValue(businessDate());
    expect(within(form).getByLabelText("Reason")).toHaveValue("Reopened");
    await user.click(within(form).getByRole("button", { name: "Reopen lead" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toEqual({
      method: "POST",
      path: `/api/v1/inquiries/${CLOSED_INQUIRY_ID}/reopen`,
      body: {
        version: 2,
        status_code: "follow_up_needed",
        next_action_date: businessDate(),
        reason: "Reopened",
      },
    });
    const due = screen.getByRole("region", { name: "Due today" });
    expect(await within(due).findByText("quietlead@example.test")).toBeInTheDocument();
    await waitFor(() => expect(within(all).queryByText("quietlead@example.test")).toBeNull());
  });

  it("reopens a closed clinic with a row edit to an open status", async () => {
    const sent = recordWrites();
    const user = userEvent.setup();
    renderApp("/?q=Meadow");
    const all = await screen.findByRole("region", { name: "All leads" });
    await within(all).findByRole("link", { name: "Meadow Wellness" });

    const row = within(all).getByRole("link", { name: "Meadow Wellness" }).closest("tr")!;
    // A clinic keeps Edit row, where staff may correct its outcome without reopening.
    expect(within(row).getByRole("button", { name: "Edit row" })).toBeInTheDocument();
    await user.click(within(row).getByRole("button", { name: "Reopen" }));
    const form = screen.getByRole("form", { name: "Reopen Meadow Wellness" });
    await user.click(within(form).getByRole("button", { name: "Reopen lead" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({
      method: "PATCH",
      path: `/api/v1/clinics/${MEADOW}`,
      body: {
        status_code: "follow_up_needed",
        next_action_date: businessDate(),
        reason: "Reopened",
      },
    });
    expect(await within(all).findByText("Follow-up needed")).toBeInTheDocument();
  });

  it("points to the sender's open inquiry when the prospect already wrote again", async () => {
    const user = userEvent.setup();
    // The sender of the closed inquiry is the sender of an open one: the sync opened it after the close.
    MOCK_LEADS.find((row) => row.lead_id === CLOSED_INQUIRY_ID)!.email = "newlead@example.test";
    renderApp("/?status=closed");
    const all = await screen.findByRole("region", { name: "All leads" });
    await within(all).findByText("newlead@example.test");

    await user.click(
      within(rowWith(all, "newlead@example.test")).getByRole("button", { name: "Reopen" }),
    );
    await user.click(screen.getByRole("button", { name: "Reopen lead" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("This sender already has an open inquiry.");
    expect(within(alert).getByRole("link", { name: "Open that inquiry" })).toHaveAttribute(
      "href",
      // Opens that inquiry's details dialog over the same filtered list.
      `/?status=closed&lead=${OPEN_EMAIL_INQUIRY}`,
    );
  });

  it("opens a closed inquiry's details without the confirm forms", async () => {
    const { dialog } = await renderLead(CLOSED_INQUIRY_ID);

    expect(await within(dialog).findByText("Closed · Lost (No response)")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Reopen" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("form", { name: "Confirm clinic name" })).toBeNull();
  });
});
