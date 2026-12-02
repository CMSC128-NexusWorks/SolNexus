import { beforeEach, describe, expect, it } from "vitest";

import { BOOKING_EVENT_ID, BOOKING_INQUIRY_ID, MOCK_USER } from "@/mocks/data";
import { setMockSession } from "@/mocks/handlers";

import { ApiError } from "./client";
import { confirmClinic, getClinicMatches, getLead, getLeadMeetings, getLeads } from "./leads";

// SNX-74 shapes (docs/contracts/google-calendar-v1.md, "API and dashboard") through the real client and the mock
// API, so the dashboard (SNX-75) builds against the same rules the backend enforces.
describe("booking inquiries, meetings and clinic matches", () => {
  beforeEach(() => setMockSession(MOCK_USER));

  const byBooking = {
    version: 1,
    clinic_name: "Brightside Clinic",
    booking_event_id: BOOKING_EVENT_ID,
    confirm_source_mapping: true as const,
    reason: "Staff reviewed the booking form's clinic name",
  };

  it("shows a booking inquiry's proposal, never as its clinic name", async () => {
    const row = await getLead(BOOKING_INQUIRY_ID);

    expect(row.clinic_name).toBeNull();
    expect(row.next_action).toBe("confirm_proposed_name");
    expect(row).toMatchObject({
      proposed_clinic_name: "Brightside Family Clinic",
      proposal_source: "booking_form",
      intent: "demo_booked",
      suggested_action: "demo_upcoming",
    });
  });

  it("lists the inquiry's meetings with the booking evidence", async () => {
    const page = await getLeadMeetings(BOOKING_INQUIRY_ID);

    expect(page.clinic_id).toBeNull();
    expect(page.items).toEqual([
      expect.objectContaining({
        booking_event_id: BOOKING_EVENT_ID,
        status: "scheduled",
        is_calendly: true,
      }),
    ]);
  });

  it("lists existing clinics the inquiry may be, with the basis", async () => {
    const { items } = await getClinicMatches(BOOKING_INQUIRY_ID);

    expect(items.map((match) => [match.clinic_name, match.basis])).toEqual([
      ["Seaside Dental & Medical", ["shared_phone"]],
    ]);
  });

  it("confirms with the booking: the inquiry becomes a clinic that keeps its meetings", async () => {
    const clinic = await confirmClinic(BOOKING_INQUIRY_ID, byBooking);

    expect(clinic).toMatchObject({ record_type: "clinic", clinic_name: "Brightside Clinic" });
    const all = await getLeads();
    expect(all.items.some((row) => row.lead_id === BOOKING_INQUIRY_ID)).toBe(false);
    const meetings = await getLeadMeetings(clinic.lead_id);
    expect(meetings.items.map((m) => [m.booking_event_id, m.proposed_clinic_name])).toEqual([
      [BOOKING_EVENT_ID, null],
    ]);
  });

  it("refuses two kinds of evidence, or a booking that is not this inquiry's", async () => {
    // Deliberately outside the Confirmation type: the API must refuse what the type forbids.
    const both = { ...byBooking, question_message_id: "q", reply_message_id: "r" } as never;
    const stranger = { ...byBooking, booking_event_id: "51000000-0000-4000-8000-000000000099" };

    await expect(confirmClinic(BOOKING_INQUIRY_ID, both)).rejects.toMatchObject({
      status: 422,
      code: "invalid_evidence",
      message: "Give either a question and reply, or a booking, as evidence",
    });
    const refused = confirmClinic(BOOKING_INQUIRY_ID, stranger);
    await expect(refused).rejects.toBeInstanceOf(ApiError);
    await expect(refused).rejects.toMatchObject({ status: 422, code: "invalid_evidence" });
  });
});
