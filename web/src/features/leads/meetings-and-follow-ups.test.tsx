import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { BOOKING_INQUIRY_ID, businessDate } from "@/mocks/data";
import { server } from "@/mocks/server";
import { renderApp, renderLead } from "@/test/render";

const LAKESIDE = "10000000-0000-4000-8000-000000000003";

/** The table row (tr) that holds a lead's link, for asserting on that row only. */
function rowOf(region: HTMLElement, name: string) {
  const row = within(region).getByRole("link", { name }).closest("tr");
  if (!row) throw new Error(`no row for ${name}`);
  return row;
}

/** SNX-75 user outcomes across the real router, query cache and HTTP client, against the mock API. */
describe("SNX-75 meetings, booking inquiries and suggested follow-ups", () => {
  it("shows the next meeting and the suggestion on lead rows", async () => {
    renderApp("/?q=Lakeside");
    const all = await screen.findByRole("region", { name: "All leads" });
    await within(all).findByRole("link", { name: "Lakeside Diagnostics" });

    const lakeside = rowOf(all, "Lakeside Diagnostics");
    expect(within(lakeside).queryByText("None booked")).toBeNull();
    expect(within(lakeside).getByText("Suggested: Demo coming up")).toBeInTheDocument();
  });

  it("shows a booking inquiry's proposed name with Confirm, and keeps Email to ask for email inquiries", async () => {
    renderApp("/");
    const needs = await screen.findByRole("region", { name: "Needs clinic name" });
    await within(needs).findByRole("link", { name: "Brightside Family Clinic" });

    const booking = rowOf(needs, "Brightside Family Clinic");
    expect(within(booking).getByText("Proposed · from booking form")).toBeInTheDocument();
    expect(
      within(booking).getByRole("link", { name: "Confirm proposed name" }),
    ).toBeInTheDocument();
    expect(within(booking).queryByText("Email to ask")).toBeNull();
    const email = rowOf(needs, "Clinic name unknown");
    expect(within(email).getByRole("link", { name: "Email to ask" })).toBeInTheDocument();
  });

  it("lists suggested follow-ups in the rules' order, beside Due today", async () => {
    renderApp("/");
    const suggested = await screen.findByRole("region", { name: "Suggested follow-ups" });
    await within(suggested).findByRole("link", { name: "Harborview Clinic" });

    const names = within(suggested)
      .getAllByRole("link")
      .map((link) => link.textContent);
    // demo_upcoming (by name, an unconfirmed inquiry sorts as "Clinic name unknown"), demo_cancelled, reply_owed,
    // prospect_quiet
    expect(names).toEqual([
      "Brightside Family Clinic",
      "Lakeside Diagnostics",
      "Riverside Family Clinic",
      "Clinic name unknown",
      "Harborview Clinic",
    ]);
    expect(within(suggested).getByText("Nudge the prospect")).toBeInTheDocument();
    expect(within(suggested).getByText("Demo cancelled")).toBeInTheDocument();
    // Riverside (demo cancelled) and Harborview (quiet) both wait on the prospect.
    expect(within(suggested).getAllByText("Waiting on the prospect")).toHaveLength(2);
  });

  it("accepts a suggestion as a reviewed, audited row edit, from the keyboard", async () => {
    const sent: unknown[] = [];
    server.use(
      http.patch("*/api/v1/inquiries/:id", async ({ request }) => {
        sent.push(await request.clone().json());
        // No response: the mock API's own handler answers.
      }),
    );
    renderApp("/");
    const suggested = await screen.findByRole("region", { name: "Suggested follow-ups" });
    const accept = await within(suggested).findByRole("button", {
      name: "Accept suggestion for Clinic name unknown",
    });

    accept.focus();
    await userEvent.keyboard("{Enter}");
    const form = screen.getByRole("form", { name: "Accept suggestion for Clinic name unknown" });
    expect(within(form).getByLabelText("Follow up on")).toHaveValue(businessDate(0));
    await userEvent.click(within(form).getByRole("button", { name: "Save follow-up" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toEqual({
      next_action_date: businessDate(0),
      version: 1,
      reason: "Accepted suggested follow-up: Reply owed",
    });
    await waitFor(() =>
      expect(screen.queryByRole("form", { name: /Accept suggestion/ })).toBeNull(),
    );
  });

  it("lists a lead's meetings, upcoming first, with cancelled and rescheduled ones written out", async () => {
    const { dialog } = await renderLead(LAKESIDE);
    const meetings = await within(dialog).findByRole("region", { name: "Meetings" });

    const upcoming = await within(meetings).findByRole("list", { name: "Upcoming meetings" });
    expect(within(upcoming).getByText("Scheduled")).toBeInTheDocument();
    expect(within(upcoming).getByText(/Rescheduled once/)).toBeInTheDocument();
    const past = within(meetings).getByRole("list", { name: "Past and cancelled meetings" });
    expect(within(past).getByText("Cancelled")).toBeInTheDocument();
  });

  it("confirms a booking inquiry from its booking, offering matching clinics first", async () => {
    const { dialog } = await renderLead(BOOKING_INQUIRY_ID);
    const form = await within(dialog).findByRole("form", { name: "Confirm proposed clinic name" });
    const link = await within(form).findByRole("radio", {
      name: /Link to Seaside Dental & Medical/,
    });
    expect(within(form).getByText(/same phone number/)).toBeInTheDocument();
    const name = within(form).getByLabelText("Clinic name");

    // Linking keeps the existing clinic's name; creating restores the proposal for correction.
    await userEvent.click(link);
    expect(name).toHaveValue("Seaside Dental & Medical");
    expect(name).toHaveAttribute("readonly");
    await userEvent.click(within(form).getByRole("radio", { name: "Create a new clinic" }));
    expect(name).toHaveValue("Brightside Family Clinic");
    await userEvent.clear(name);
    await userEvent.type(name, "Brightside Clinic");
    await userEvent.type(within(form).getByLabelText("Reason"), "Booking form reviewed");
    await userEvent.click(within(form).getByRole("checkbox"));
    await userEvent.click(within(form).getByRole("button", { name: "Confirm clinic" }));

    // The dialog switches to the confirmed clinic, which keeps the inquiry's meetings. Confirming refetches every
    // dashboard table behind the dialog before the switch, the slowest step in the suite, so it gets the most time.
    const confirmed = await screen.findByRole(
      "dialog",
      { name: "Brightside Clinic" },
      { timeout: 10_000 },
    );
    const meetings = await within(confirmed).findByRole("region", { name: "Meetings" });
    expect(await within(meetings).findByText("Scheduled")).toBeInTheDocument();
  });

  it("cites the booking whose form proposed the name, not the meeting that comes first", async () => {
    // Two bookings: the older one ("Old Clinic") starts sooner, so the API lists it first; the newer one's form
    // proposed the name the inquiry shows. The default evidence must be the newer one.
    const meeting = (id: string, startsInDays: number, bookedDaysAgo: number, clinic: string) => ({
      meeting_id: `60000000-0000-4000-8000-00000000009${id}`,
      status: "scheduled",
      starts_at: new Date(Date.now() + startsInDays * 86_400_000).toISOString(),
      ends_at: null,
      event_timezone: "Asia/Manila",
      booked_at: new Date(Date.now() - bookedDaysAgo * 86_400_000).toISOString(),
      last_changed_at: null,
      reschedule_count: 0,
      is_calendly: true,
      booking_event_id: `51000000-0000-4000-8000-00000000009${id}`,
      proposed_clinic_name: clinic,
    });
    const sent: { booking_event_id?: string }[] = [];
    server.use(
      http.get("*/api/v1/leads/:leadId/meetings", ({ params }) =>
        params.leadId === BOOKING_INQUIRY_ID
          ? HttpResponse.json({
              as_of: new Date().toISOString(),
              published_at: new Date().toISOString(),
              lead_id: BOOKING_INQUIRY_ID,
              clinic_id: null,
              next_cursor: null,
              items: [
                meeting("1", 1, 9, "Old Clinic"),
                meeting("2", 5, 1, "Brightside Family Clinic"),
              ],
            })
          : undefined,
      ),
      http.post("*/api/v1/inquiries/:id/confirm-clinic", async ({ request }) => {
        sent.push((await request.clone().json()) as { booking_event_id?: string });
      }),
    );
    const { dialog } = await renderLead(BOOKING_INQUIRY_ID);
    const form = await within(dialog).findByRole("form", { name: "Confirm proposed clinic name" });
    await within(form).findByRole("radio", { name: "Create a new clinic" });
    await within(form).findAllByText(/form: Brightside Family Clinic/);

    await userEvent.type(within(form).getByLabelText("Reason"), "Booking form reviewed");
    await userEvent.click(within(form).getByRole("checkbox"));
    await userEvent.click(within(form).getByRole("button", { name: "Confirm clinic" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].booking_event_id).toBe("51000000-0000-4000-8000-000000000092");
  });

  it("refuses to confirm without a reason and a reviewed booking", async () => {
    const { dialog } = await renderLead(BOOKING_INQUIRY_ID);
    const form = await within(dialog).findByRole("form", { name: "Confirm proposed clinic name" });
    await within(form).findByRole("radio", { name: "Create a new clinic" });

    await userEvent.click(within(form).getByRole("button", { name: "Confirm clinic" }));

    expect(within(form).getByRole("alert")).toHaveTextContent(
      /give a reason and confirm your review/,
    );
  });
});
