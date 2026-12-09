import type {
  ClinicMatch,
  ImportResult,
  Interaction,
  LeadRow,
  Meeting,
  StaffUser,
} from "@/lib/api/types";

// Synthetic data only: invented clinics, example.test emails, placeholder numbers.
// Never paste real client rows here (see docs/implementation_roadmap.md).
// Shapes follow docs/contracts/fixtures/phase1-api-examples-v1.json.

export const MOCK_USER: StaffUser = {
  user_id: "00000000-0000-4000-8000-000000000001",
  email: "staff@example.test",
};

/** Today's Asia/Manila business date as YYYY-MM-DD, offset by `days`. */
export function businessDate(days = 0, now = new Date()) {
  const shifted = new Date(now.getTime() + days * 86_400_000);
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Manila" }).format(shifted);
}

function daysAgo(days: number, hour = 9) {
  const date = new Date();
  date.setUTCDate(date.getUTCDate() - days);
  date.setUTCHours(hour, 0, 0, 0);
  return date.toISOString();
}

/** A UTC instant `days` from now at `hour`:00 UTC (negative days are in the past). */
function daysAhead(days: number, hour = 2) {
  const date = new Date();
  date.setUTCDate(date.getUTCDate() + days);
  date.setUTCHours(hour, 0, 0, 0);
  return date.toISOString();
}

const clinicId = (n: number) => `10000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

export const BOOKING_INQUIRY_ID = "70000000-0000-4000-8000-000000000002";
export const CLOSED_INQUIRY_ID = "70000000-0000-4000-8000-000000000003";
export const BOOKING_EVENT_ID = "51000000-0000-4000-8000-000000000001";

export const MOCK_LEADS: LeadRow[] = [
  {
    lead_id: clinicId(1),
    record_type: "clinic",
    clinic_id: clinicId(1),
    clinic_name: "Harborview Clinic",
    clinic_name_state: "confirmed",
    contact_person: "Sam Example",
    contact_number: "0917 000 0101",
    email: "harborview@example.test",
    status_code: "proposal_sent",
    next_action_date: businessDate(-2),
    next_step: "Follow-up call agreed",
    last_contact_at: daysAgo(7),
    channels: ["gmail"],
    version: 1,
    intent: "email_inquiry",
    waiting_on: "prospect",
    suggested_action: "prospect_quiet",
  },
  {
    lead_id: clinicId(2),
    record_type: "clinic",
    clinic_id: clinicId(2),
    clinic_name: "Riverside Family Clinic",
    clinic_name_state: "confirmed",
    contact_person: "Alex Sample",
    contact_number: "0918 000 0202",
    email: "riverside@example.test",
    status_code: "follow_up_needed",
    next_action_date: businessDate(0),
    next_step: "Asked us to call back this week",
    last_contact_at: daysAgo(7),
    channels: ["gmail"],
    version: 1,
    // SNX-82: they cancelled their demo two days ago and SolTech has not written since.
    intent: "demo_booked",
    waiting_on: "prospect",
    suggested_action: "demo_cancelled",
  },
  {
    lead_id: clinicId(3),
    record_type: "clinic",
    clinic_id: clinicId(3),
    clinic_name: "Lakeside Diagnostics",
    clinic_name_state: "confirmed",
    contact_person: "Jordan Placeholder",
    contact_number: "0920 000 0303",
    email: "lakeside@example.test",
    status_code: "awaiting_demo",
    next_action_date: businessDate(0),
    next_step: "Waiting on their admin to confirm",
    last_contact_at: daysAgo(9),
    channels: ["gmail"],
    version: 1,
    // SNX-74: a demo is booked through Calendly, and their last email still awaits a reply.
    next_meeting_at: daysAhead(3),
    intent: "demo_booked",
    waiting_on: "soltech",
    suggested_action: "demo_upcoming",
    // FR-13: the AI's read of their email thread (synthetic; a suggestion, never staff-verified).
    insight: {
      summary:
        "Diagnostic centre with two branches wants lab results online; worried their provincial internet drops during clinic hours.",
      urgency: "high",
      intent: "demo_request",
      topic: "Offline mode and lab results",
      objections: ["internet_reliability", "data_migration"],
      pain_points: ["paper lab logbooks", "internet outages"],
      sentiment: "positive",
      suggested_next_step: "Reply today and show offline charting in Thursday's demo.",
      provider: "gemini",
      model: "gemini-3.5-flash-lite",
      prompt_version: "v1",
      generated_at: daysAgo(1),
    },
  },
  {
    lead_id: clinicId(4),
    record_type: "clinic",
    clinic_id: clinicId(4),
    clinic_name: "Hilltop Pediatrics",
    clinic_name_state: "confirmed",
    contact_person: "Casey Test",
    contact_number: "0915 000 0404",
    email: null,
    status_code: "contacted",
    next_action_date: businessDate(3),
    next_step: "No answer, try again",
    last_contact_at: daysAgo(3),
    channels: ["gmail"],
    version: 1,
  },
  {
    lead_id: clinicId(5),
    record_type: "clinic",
    clinic_id: clinicId(5),
    clinic_name: "Meadow Wellness",
    clinic_name_state: "confirmed",
    contact_person: "Robin Demo",
    contact_number: "0917 000 0505",
    email: "meadow@example.test",
    status_code: "closed",
    next_action_date: businessDate(-5),
    last_contact_at: daysAgo(18),
    channels: ["gmail"],
    version: 1,
  },
  {
    lead_id: clinicId(6),
    record_type: "clinic",
    clinic_id: clinicId(6),
    clinic_name: "Seaside Dental & Medical",
    clinic_name_state: "confirmed",
    contact_person: null,
    contact_number: "0921 000 0606",
    email: null,
    status_code: null,
    next_action_date: null,
    last_contact_at: null,
    channels: [],
    version: 1,
  },
  {
    lead_id: "70000000-0000-4000-8000-000000000001",
    record_type: "inquiry",
    clinic_id: null,
    clinic_name: null,
    clinic_name_state: "unknown",
    contact_person: null,
    contact_number: null,
    email: "newlead@example.test",
    status_code: null,
    next_action: "request_clinic_name",
    next_action_date: null,
    last_contact_at: daysAgo(1, 2),
    channels: ["gmail"],
    version: 1,
    intent: "email_inquiry",
    waiting_on: "soltech",
    suggested_action: "reply_owed",
    insight: {
      summary:
        "New clinic asking for pricing for three doctors and whether old paper charts can be moved over.",
      urgency: "medium",
      intent: "pricing_inquiry",
      topic: "Pricing for three doctors",
      objections: ["price", "data_migration"],
      pain_points: ["paper charts"],
      sentiment: "neutral",
      suggested_next_step: "Send the three-doctor price and ask for the clinic's name.",
      provider: "gemini",
      model: "gemini-3.5-flash-lite",
      prompt_version: "v1",
      generated_at: daysAgo(1),
    },
  },
  // SNX-74: someone booked a demo without ever emailing. The booking form proposed a clinic name, which staff
  // confirm with the booking as evidence; until then the clinic name stays unknown.
  {
    lead_id: BOOKING_INQUIRY_ID,
    record_type: "inquiry",
    clinic_id: null,
    clinic_name: null,
    clinic_name_state: "unknown",
    contact_person: null,
    contact_number: null,
    email: "dana@brightside.example.test",
    status_code: null,
    next_action: "confirm_proposed_name",
    next_action_date: null,
    last_contact_at: null,
    channels: ["gmail"],
    version: 1,
    next_meeting_at: daysAhead(2),
    intent: "demo_booked",
    waiting_on: null,
    suggested_action: "demo_upcoming",
    proposed_clinic_name: "Brightside Family Clinic",
    proposed_contact_person: "Dana Example",
    // Shares its last 10 digits with Seaside Dental & Medical, so clinic matches have something to show.
    proposed_contact_number: "0921 000 0606",
    proposal_source: "booking_form",
  },
  // SNX-83: an inquiry closed as lost (it went quiet). It stays in All leads under Closed, read-only until reopened.
  {
    lead_id: CLOSED_INQUIRY_ID,
    record_type: "inquiry",
    clinic_id: null,
    clinic_name: null,
    clinic_name_state: "unknown",
    contact_person: null,
    contact_number: null,
    email: "quietlead@example.test",
    status_code: "closed",
    close_outcome: "lost",
    lost_reason: "no_response",
    next_action: null,
    next_action_date: null,
    last_contact_at: daysAgo(40),
    channels: ["gmail"],
    version: 2,
  },
];

/** Meetings per lead, in the API's order: upcoming first, then the rest latest first. */
export const MOCK_MEETINGS: Record<string, Meeting[]> = {
  [clinicId(2)]: [
    {
      meeting_id: "60000000-0000-4000-8000-000000000005",
      status: "cancelled",
      starts_at: daysAhead(1),
      ends_at: daysAhead(1, 1),
      event_timezone: "Asia/Manila",
      booked_at: daysAgo(10),
      last_changed_at: daysAgo(2),
      reschedule_count: 0,
      is_calendly: true,
      booking_event_id: null,
      proposed_clinic_name: null,
    },
  ],
  [clinicId(3)]: [
    {
      meeting_id: "60000000-0000-4000-8000-000000000003",
      status: "scheduled",
      starts_at: daysAhead(3),
      ends_at: daysAhead(3, 3),
      event_timezone: "Asia/Manila",
      booked_at: daysAgo(4),
      last_changed_at: daysAgo(2),
      reschedule_count: 1,
      is_calendly: true,
      booking_event_id: null,
      proposed_clinic_name: null,
    },
    {
      meeting_id: "60000000-0000-4000-8000-000000000004",
      status: "cancelled",
      starts_at: daysAgo(6, 2),
      ends_at: daysAgo(6, 3),
      event_timezone: "Asia/Manila",
      booked_at: daysAgo(12),
      last_changed_at: daysAgo(7),
      reschedule_count: 0,
      is_calendly: true,
      booking_event_id: null,
      proposed_clinic_name: null,
    },
  ],
  [BOOKING_INQUIRY_ID]: [
    {
      meeting_id: "60000000-0000-4000-8000-000000000001",
      status: "scheduled",
      starts_at: daysAhead(2),
      ends_at: daysAhead(2, 3),
      event_timezone: "Asia/Manila",
      booked_at: daysAgo(1),
      last_changed_at: daysAgo(1),
      reschedule_count: 0,
      is_calendly: true,
      booking_event_id: BOOKING_EVENT_ID,
      proposed_clinic_name: "Brightside Family Clinic",
    },
  ],
};

/** Clinic matches per inquiry, as the API computes them (candidates-v1 bases). */
export const MOCK_CLINIC_MATCHES: Record<string, ClinicMatch[]> = {
  [BOOKING_INQUIRY_ID]: [
    {
      clinic_id: clinicId(6),
      clinic_name: "Seaside Dental & Medical",
      version: 1,
      basis: ["shared_phone"],
    },
  ],
};

export const MOCK_HISTORY: Record<string, Interaction[]> = {
  [clinicId(3)]: [
    {
      raw_message_id: "30000000-0000-4000-8000-000000000003",
      channel: "gmail",
      direction: "inbound",
      event_at: daysAgo(9, 6),
      excerpt: "Thanks for the proposal. Let me check with our admin about scheduling the demo.",
      topic: null,
      derived_status_code: "awaiting_demo",
    },
    {
      raw_message_id: "30000000-0000-4000-8000-000000000002",
      channel: "gmail",
      direction: "outbound",
      event_at: daysAgo(13, 1),
      excerpt: "Sending over the proposal and pricing we discussed.",
      topic: null,
      derived_status_code: "proposal_sent",
    },
    {
      raw_message_id: "30000000-0000-4000-8000-000000000001",
      channel: "gmail",
      direction: "inbound",
      event_at: daysAgo(19, 12),
      excerpt: "Interested in your EMR. How much per month?",
      topic: null,
      derived_status_code: null,
    },
  ],
};

const importRowId = (n: number) => `30000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

/**
 * The contract's synthetic workbook right after upload: Harborview is on both sheets, so its two rows
 * wait for a staff decision; rows without a facility are rejected.
 */
export const MOCK_IMPORT_RESULT: ImportResult = {
  batch_id: "20000000-0000-4000-8000-000000000001",
  state: "needs_review",
  original_filename: "synthetic-lead-import-v1.xlsx",
  uploaded_at: "2026-10-30T07:00:00Z",
  counts: {
    created_clinics: 2,
    accepted_rows: 2,
    needs_review_rows: 2,
    rejected_rows: 2,
    skipped_rows: 0,
  },
  rows: [
    {
      import_row_id: importRowId(1),
      sheet: "Jacks Calling Sheet",
      row: 2,
      result: "needs_review",
      clinic_id: null,
      match_basis: null,
      reasons: [],
      warnings: ["unconfirmed_columns_held"],
      review_group: importRowId(1),
      candidates: [
        {
          import_row_id: importRowId(4),
          sheet: "Ljs Calling Sheet",
          row: 1,
          clinic_id: null,
          clinic_name: null,
          basis: ["exact_name", "shared_email"],
        },
      ],
      proposed_fields: {
        clinic_name: "Harborview Clinic",
        contact_number: "0917 000 0199",
        email: "harborview@example.test",
        status_code: "contacted",
        next_step: "Call next week",
      },
    },
    {
      import_row_id: importRowId(2),
      sheet: "Jacks Calling Sheet",
      row: 3,
      result: "rejected",
      clinic_id: null,
      match_basis: null,
      reasons: ["missing_facility"],
      warnings: [],
      review_group: null,
      candidates: [],
      proposed_fields: null,
    },
    {
      import_row_id: importRowId(3),
      sheet: "Jacks Calling Sheet",
      row: 4,
      result: "accepted",
      clinic_id: clinicId(3),
      match_basis: "new_clinic",
      reasons: [],
      warnings: [],
      review_group: null,
      candidates: [],
      proposed_fields: null,
    },
    {
      import_row_id: importRowId(4),
      sheet: "Ljs Calling Sheet",
      row: 1,
      result: "needs_review",
      clinic_id: null,
      match_basis: null,
      reasons: [],
      warnings: [],
      review_group: importRowId(1),
      candidates: [
        {
          import_row_id: importRowId(1),
          sheet: "Jacks Calling Sheet",
          row: 2,
          clinic_id: null,
          clinic_name: null,
          basis: ["exact_name", "shared_email"],
        },
      ],
      proposed_fields: {
        clinic_name: "Harborview Clinic",
        contact_number: "0917 000 0101",
        email: "harborview@example.test",
        calling_notes: "Asked for a follow-up email",
        person_spoken_to: "Sam Example",
        contact_person: "Sam Example",
      },
    },
    {
      import_row_id: importRowId(5),
      sheet: "Ljs Calling Sheet",
      row: 2,
      result: "rejected",
      clinic_id: null,
      match_basis: null,
      reasons: ["missing_facility"],
      warnings: [],
      review_group: null,
      candidates: [],
      proposed_fields: null,
    },
    {
      import_row_id: importRowId(6),
      sheet: "Ljs Calling Sheet",
      row: 3,
      result: "accepted",
      clinic_id: clinicId(4),
      match_basis: "new_clinic",
      reasons: [],
      warnings: [],
      review_group: null,
      candidates: [],
      proposed_fields: null,
    },
  ],
  field_reviews: [],
};
