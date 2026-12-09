import { delay, http, HttpResponse } from "msw";

import type { Confirmation } from "@/lib/api/leads";
import type {
  ApiErrorBody,
  ClinicMatchesPage,
  ClosedInquiry,
  FieldReviewResolution,
  HistoryPage,
  InquiryReopen,
  ImportDecisionRequest,
  ImportResult,
  LeadRow,
  LeadsPage,
  LostReason,
  MeetingsPage,
  StaffUser,
  StatusCode,
  PipelineStatus,
} from "@/lib/api/types";

import { mockAtRisk, mockOverview, mockResponseTimes, type AnalyticsMockState } from "./analytics";
import { getMockScenario } from "./scenarios";
import { MOCK_CREDENTIALS } from "./credentials";
import {
  businessDate,
  MOCK_CLINIC_MATCHES,
  MOCK_HISTORY,
  MOCK_IMPORT_RESULT,
  MOCK_LEADS,
  MOCK_MEETINGS,
  MOCK_USER,
} from "./data";

// Mock implementation of the proposed /api/v1 contract. "*" matches any API origin.
const api = (path: string) => `*/api/v1${path}`;

function error(status: number, code: string, message: string) {
  return HttpResponse.json<ApiErrorBody>({ error: { code, message, details: [] } }, { status });
}

// Stands in for the server-side session behind the HttpOnly cookie. Kept per tab so a reload in
// mock mode stays signed in, like the real cookie.
const MOCK_SESSION_KEY = "solnexus.mock-session";

/** Start or end the mock API's session. Tests use it to begin signed in or signed out. */
export function setMockSession(user: StaffUser | null) {
  if (user) sessionStorage.setItem(MOCK_SESSION_KEY, JSON.stringify(user));
  else sessionStorage.removeItem(MOCK_SESSION_KEY);
}

function mockSessionUser(): StaffUser | null {
  const raw = sessionStorage.getItem(MOCK_SESSION_KEY);
  return raw ? (JSON.parse(raw) as StaffUser) : null;
}

const unauthorized = () => error(401, "unauthorized", "Sign in required");

// Per-tab mutable synthetic records let the mock demonstrate row edits without claiming a real import.
const originalLeads = structuredClone(MOCK_LEADS);
// A booking confirmation moves the inquiry's meetings to its new clinic, so meetings are per-tab state too.
const originalMeetings = structuredClone(MOCK_MEETINGS);
export function resetMockLeads() {
  MOCK_LEADS.splice(0, MOCK_LEADS.length, ...structuredClone(originalLeads));
  for (const key of Object.keys(MOCK_MEETINGS)) delete MOCK_MEETINGS[key];
  Object.assign(MOCK_MEETINGS, structuredClone(originalMeetings));
}

/** Predictable synthetic failures exercise the same HTTP boundary as the real API. */
async function readFailure() {
  const scenario = getMockScenario();
  if (scenario === "loading") await delay(2000);
  if (scenario === "session-expired") return unauthorized();
  if (scenario === "api-error") return error(503, "data_unavailable", "Synthetic API unavailable");
  return null;
}

function validation(field: string, reason: string) {
  return HttpResponse.json<ApiErrorBody>(
    {
      error: {
        code: "validation_error",
        message: "Request validation failed",
        details: [{ field, reason }],
      },
    },
    { status: 422 },
  );
}

/** Which analytics the mock serves: before gold's first build, nearly no data yet, or the full synthetic story. */
function analyticsState(): AnalyticsMockState {
  const scenario = getMockScenario();
  return scenario === "analytics-empty"
    ? "empty"
    : scenario === "analytics-insufficient"
      ? "insufficient"
      : "normal";
}

// A mock read must not advance publication time any more than a real read does.
const publishedSnapshot = Date.now() - 6 * 60_000;
function publicationTime() {
  return new Date(
    publishedSnapshot - (getMockScenario() === "pipeline-stale" ? 174 * 60_000 : 0),
  ).toISOString();
}

function page(items: LeadRow[]): LeadsPage {
  const now = new Date();
  return {
    as_of: now.toISOString(),
    published_at: publicationTime(),
    items,
    next_cursor: null,
  };
}

// Due rule from the contract: non-closed rows with next_action_date <= today (Manila), overdue first.
function dueRows(today = businessDate()) {
  return MOCK_LEADS.filter(
    (lead) =>
      lead.status_code !== "closed" &&
      lead.next_action_date !== null &&
      lead.next_action_date <= today,
  ).sort((a, b) => a.next_action_date!.localeCompare(b.next_action_date!));
}

// FR-19 export columns from the data/API contract. The real export (SNX-53) is a spreadsheet; the
// mock answers with CSV so mock mode still saves a file that opens, without a workbook library.
// Columns the mock rows don't carry (point_person, discovery_source, origin) are left blank.
const EXPORT_COLUMNS = [
  "lead_id",
  "record_type",
  "clinic_name",
  "clinic_name_state",
  "contact_person",
  "contact_number",
  "email",
  "region",
  "province",
  "municipality",
  "address",
  "status_code",
  "next_action_date",
  "next_step",
  "calling_notes",
  "person_spoken_to",
  "point_person",
  "discovery_source",
  "last_contact_at",
  "origin",
] as const;

function exportCsv() {
  const cell = (value: unknown) => {
    let text = value == null ? "" : String(value);
    // The contract requires escaping formula-leading text so a cell can't run as a formula.
    if (/^[=+\-@]/.test(text)) text = `'${text}`;
    return `"${text.replace(/"/g, '""')}"`;
  };
  const rows = MOCK_LEADS.map((lead) => {
    const record = lead as unknown as Record<string, unknown>;
    return EXPORT_COLUMNS.map((column) => cell(record[column])).join(",");
  });
  // First line is the contract's format/version marker and snapshot time.
  const marker = ["solnexus-leads-v1", new Date().toISOString()].map(cell).join(",");
  return [marker, EXPORT_COLUMNS.join(","), ...rows].join("\r\n") + "\r\n";
}

// The mock import batch, changed by decisions and review resolutions. Tests can reset it.
let mockImport: ImportResult = structuredClone(MOCK_IMPORT_RESULT);

// Files the mock has "imported", so a second upload of the same file reports a replay.
const mockUploadedFiles = new Set<string>();

export function resetMockImport() {
  mockImport = structuredClone(MOCK_IMPORT_RESULT);
  mockUploadedFiles.clear();
}

// Recount like the real API: needs_review while a row awaits a decision or a field review is open.
function recountMockImport() {
  const rows = mockImport.rows;
  const count = (result: string) => rows.filter((row) => row.result === result).length;
  const created = new Set(
    rows
      .filter((row) => row.match_basis === "new_clinic" || row.match_basis === "staff_new_clinic")
      .map((row) => row.clinic_id),
  );
  mockImport.counts = {
    created_clinics: created.size,
    accepted_rows: count("accepted"),
    needs_review_rows: count("needs_review"),
    rejected_rows: count("rejected"),
    skipped_rows: count("skipped"),
  };
  const openReview = mockImport.field_reviews.some((review) => review.state === "unresolved");
  mockImport.state = count("needs_review") > 0 || openReview ? "needs_review" : "completed";
}

export const handlers = [
  // Gold analytics (FR-15). Ranges mirror the API's Query limits, so a bad request gets the same 422.
  ...(
    [
      ["/analytics/overview", "months", 6, 1, 12, mockOverview],
      ["/analytics/response-times", "weeks", 26, 4, 52, mockResponseTimes],
      ["/analytics/at-risk", "limit", 20, 1, 100, mockAtRisk],
    ] as const
  ).map(([path, name, fallback, min, max, build]) =>
    http.get(api(path), async ({ request }) => {
      if (!mockSessionUser()) return unauthorized();
      const failure = await readFailure();
      if (failure) return failure;
      const raw = new URL(request.url).searchParams.get(name);
      const value = raw === null ? fallback : Number(raw);
      if (!Number.isInteger(value) || value < min || value > max)
        return validation(name, `Use a whole number from ${min} to ${max}`);
      return HttpResponse.json(build(value, new Date(publishedSnapshot), analyticsState()));
    }),
  ),
  http.get(api("/pipeline/status"), async () => {
    if (!mockSessionUser()) return unauthorized();
    const failure = await readFailure();
    if (failure) return failure;
    const scenario = getMockScenario();
    const now = new Date();
    const published = publicationTime();
    const status = scenario === "pipeline-failed" ? ("failed" as const) : ("succeeded" as const);
    const payload: PipelineStatus = {
      as_of: now.toISOString(),
      published_at: published,
      last_run_status: status,
      is_stale: scenario === "pipeline-stale",
      stale_after_minutes: 120,
      // Every pipeline the API lists (one row each, even before a first run), in the API's alphabetical order:
      // both ingests, AI enrichment and gold analytics, then the silver publish.
      pipelines: [
        ...(
          ["calendar_ingest", "conversation_enrich", "gmail_ingest", "gold_publish"] as const
        ).map((pipeline) => ({
          pipeline,
          last_run_status: "succeeded" as const,
          last_run_started_at: published,
          last_run_finished_at: published,
          last_succeeded_at: published,
          last_succeeded_data_as_of: null,
        })),
        {
          pipeline: "silver_publish",
          last_run_status: status,
          last_run_started_at: published,
          last_run_finished_at: now.toISOString(),
          last_succeeded_at: published,
          last_succeeded_data_as_of: published,
        },
      ],
    };
    return HttpResponse.json(payload);
  }),
  // Must come before "/leads/:id", which would otherwise treat "export" as a lead ID.
  http.get(api("/leads/export"), async () => {
    if (!mockSessionUser()) return unauthorized();
    const failure = await readFailure();
    if (failure) return failure;
    return new HttpResponse(exportCsv(), {
      headers: { "Content-Type": "text/csv; charset=utf-8" },
    });
  }),
  http.get(api("/leads/needs-name"), async () => {
    if (!mockSessionUser()) return unauthorized();
    const failure = await readFailure();
    if (failure) return failure;
    return HttpResponse.json(
      // Open work only: an inquiry closed as lost is no longer waiting for its name (SNX-83).
      page(
        MOCK_LEADS.filter(
          (r) => r.record_type === "inquiry" && !r.next_action_date && r.status_code !== "closed",
        ),
      ),
    );
  }),
  // Suggested follow-ups (SNX-75): rows with a suggestion, in the lead follow-up contract's rule order.
  http.get(api("/leads/suggested"), async () => {
    await delay(300);
    if (!mockSessionUser()) return unauthorized();
    const failure = await readFailure();
    if (failure) return failure;
    const order = [
      "demo_upcoming",
      "demo_cancelled",
      "demo_follow_up",
      "reply_owed",
      "suggest_close",
      "prospect_quiet",
    ];
    const name = (row: LeadRow) => (row.clinic_name ?? "Clinic name unknown").toLowerCase();
    // A closed lead leaves the list at once, as in the API (its suggestion is a snapshot, its status is live).
    const items = MOCK_LEADS.filter((row) => row.suggested_action && row.status_code !== "closed")
      .map((row) => ({ row, rank: order.indexOf(row.suggested_action as string) }))
      .sort((a, b) => a.rank - b.rank || name(a.row).localeCompare(name(b.row)))
      .map(({ row }) => row);
    return HttpResponse.json(page(items));
  }),
  http.get(api("/leads/:id"), async ({ params, request }) => {
    if (!mockSessionUser()) return unauthorized();
    const failure = await readFailure();
    if (failure) return failure;
    if (params.id === "due") {
      const date = new URL(request.url).searchParams.get("date") ?? undefined;
      if (
        date &&
        (!/^\d{4}-\d{2}-\d{2}$/.test(date) ||
          Number.isNaN(Date.parse(date)) ||
          new Date(date).toISOString().slice(0, 10) !== date)
      )
        return validation("date", "Use an ISO business date");
      return HttpResponse.json(page(getMockScenario() === "empty-due" ? [] : dueRows(date)));
    }
    const row = MOCK_LEADS.find((r) => r.lead_id === params.id);
    return row ? HttpResponse.json(row) : error(404, "not_found", "Lead not found");
  }),

  // Manual clinic creation mirrors the authenticated SNX-48 route while keeping records synthetic and tab-local.
  http.post(api("/clinics"), async ({ request }) => {
    if (!mockSessionUser()) return unauthorized();
    const failure = await readFailure();
    if (failure) return failure;
    const body = (await request.json()) as {
      clinic_name?: string;
      contact_person?: string | null;
      contact_number?: string | null;
      email?: string | null;
      status_code?: StatusCode | null;
      next_action_date?: string | null;
      discovery_source?: string | null;
    };
    if (!body.clinic_name?.trim()) return validation("clinic_name", "Clinic name is required");
    if (body.email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(body.email))
      return validation("email", "Enter a valid email address");
    if (
      body.status_code &&
      !"contacted proposal_sent awaiting_demo follow_up_needed"
        .split(" ")
        .includes(body.status_code)
    )
      return validation("status_code", "Choose an open clinic status");
    const leadId = crypto.randomUUID();
    const row: LeadRow = {
      lead_id: leadId,
      clinic_id: leadId,
      record_type: "clinic",
      clinic_name: body.clinic_name.trim(),
      clinic_name_state: "confirmed",
      contact_person: body.contact_person?.trim() || null,
      contact_number: body.contact_number?.trim() || null,
      email: body.email?.trim() || null,
      status_code: body.status_code ?? null,
      next_action_date: body.next_action_date ?? null,
      discovery_source: body.discovery_source?.trim() || null,
      version: 1,
      pending_projection: true,
      channels: [],
    };
    MOCK_LEADS.push(row);
    return HttpResponse.json(row, { status: 201 });
  }),

  ...(["clinics", "inquiries"] as const).map((kind) =>
    http.patch(api(`/${kind}/:id`), async ({ params, request }) => {
      if (!mockSessionUser()) return unauthorized();
      const row = MOCK_LEADS.find(
        (r) =>
          r.lead_id === params.id && r.record_type === (kind === "clinics" ? "clinic" : "inquiry"),
      );
      if (!row) return error(404, "not_found", "Lead not found");
      if (kind === "inquiries" && row.status_code === "closed")
        return error(
          409,
          "inquiry_closed",
          "This inquiry is closed. Reopen it before changing it.",
        );
      const body = (await request.json()) as Partial<LeadRow> & { reason?: string };
      if (!Number.isInteger(body.version) || (body.version ?? 0) < 1)
        return validation("version", "A positive version is required");
      if (body.version !== row.version)
        return error(409, "version_conflict", "This row changed. Refresh before retrying.");
      if (kind === "inquiries" && Object.prototype.hasOwnProperty.call(body, "clinic_name"))
        return error(
          422,
          "confirmation_evidence_required",
          "Clinic name requires staff-reviewed reply evidence",
        );
      // Mirrors the API's close rules (gold-analytics-v1.md): an inquiry closes through its own endpoint, and a
      // clinic close names its outcome.
      if (kind === "inquiries" && (body.status_code === "closed" || "close_outcome" in body))
        return error(422, "use_close_endpoint", "Close an inquiry with POST /inquiries/{id}/close");
      if (kind === "clinics" && body.status_code === "closed" && !body.close_outcome)
        return validation("close_outcome", "Choose won or lost when closing");
      if (kind === "clinics" && body.close_outcome === "lost" && !body.lost_reason)
        return validation("lost_reason", "Say why the lead was lost");
      const inquiryFields = [
        "contact_person",
        "contact_number",
        "email",
        "status_code",
        "next_action_date",
        "next_step",
        "calling_notes",
      ];
      const allowed =
        kind === "inquiries"
          ? inquiryFields
          : [
              ...inquiryFields,
              "clinic_name",
              "person_spoken_to",
              "region",
              "province",
              "municipality",
              "address",
              "close_outcome",
              "lost_reason",
            ];
      for (const [field, value] of Object.entries(body)) {
        if (![...allowed, "version", "reason"].includes(field))
          return validation(field, "This field is not editable for this record");
        if (
          field !== "version" &&
          value !== null &&
          (typeof value !== "string" || value.length > 4000)
        )
          return validation(field, "Use text or null");
      }
      if (
        body.clinic_name !== undefined &&
        (!body.clinic_name?.trim() ||
          (body.clinic_name !== row.clinic_name && !body.reason?.trim()))
      )
        return validation("clinic_name", "A name correction requires a nonblank name and reason");
      if (
        body.email !== undefined &&
        body.email !== null &&
        !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(body.email)
      )
        return validation("email", "Enter a valid email address");
      if (
        body.status_code !== undefined &&
        body.status_code !== null &&
        !["contacted", "proposal_sent", "awaiting_demo", "follow_up_needed", "closed"].includes(
          body.status_code,
        )
      )
        return validation("status_code", "Choose an approved status");
      if (
        body.next_action_date !== undefined &&
        body.next_action_date !== null &&
        (!/^\d{4}-\d{2}-\d{2}$/.test(body.next_action_date) ||
          Number.isNaN(Date.parse(body.next_action_date)) ||
          new Date(body.next_action_date).toISOString().slice(0, 10) !== body.next_action_date)
      )
        return validation("next_action_date", "Use an ISO business date");
      if (getMockScenario() === "validation-error")
        return validation("email", "Synthetic email validation error");
      const changes = Object.entries(body).filter(
        ([field, value]) => allowed.includes(field) && row[field as keyof LeadRow] !== value,
      );
      if (changes.length) {
        for (const [field, value] of changes) Object.assign(row, { [field]: value });
        // As the API: a lead that leaves "closed" has no outcome until it closes again.
        if (row.status_code !== "closed")
          Object.assign(row, { close_outcome: null, lost_reason: null });
        row.version += 1;
        row.pending_projection = true;
      }
      return HttpResponse.json(row);
    }),
  ),

  // Close an inquiry as lost: like the API, it leaves the open-work lists but stays in All leads (SNX-83).
  http.post<{ id: string }, { version?: number; lost_reason?: LostReason; reason?: string }>(
    api("/inquiries/:id/close"),
    async ({ params, request }) => {
      if (!mockSessionUser()) return unauthorized();
      const body = await request.json();
      const inquiry = MOCK_LEADS.find(
        (r) => r.lead_id === params.id && r.record_type === "inquiry",
      );
      if (!inquiry) return error(404, "not_found", "Lead not found");
      if (inquiry.status_code === "closed")
        return error(
          409,
          "inquiry_closed",
          "This inquiry is closed. Reopen it before changing it.",
        );
      if (body.version !== inquiry.version)
        return error(409, "version_conflict", "This row changed. Refresh before retrying.");
      if (!body.lost_reason) return validation("lost_reason", "Say why the lead was lost");
      Object.assign(inquiry, {
        version: inquiry.version + 1,
        status_code: "closed",
        close_outcome: "lost",
        lost_reason: body.lost_reason,
        next_action: null,
        suggested_action: null,
      } satisfies Partial<LeadRow>);
      return HttpResponse.json({
        lead_id: inquiry.lead_id,
        record_type: "inquiry",
        version: inquiry.version,
        state: "closed",
        status_code: "closed",
        close_outcome: "lost",
        lost_reason: body.lost_reason,
        closed_at: new Date().toISOString(),
        // `satisfies` makes the typechecker hold this mock to the API's response shape.
      } satisfies ClosedInquiry);
    },
  ),

  // Reopen an inquiry closed as lost (SNX-83), with the API's rules: a reason, an open status, the version, and one
  // open inquiry per sender (the mock has no source identity, so the email stands in for it).
  http.post<{ id: string }, Partial<InquiryReopen>>(
    api("/inquiries/:id/reopen"),
    async ({ params, request }) => {
      if (!mockSessionUser()) return unauthorized();
      const body = await request.json();
      const inquiry = MOCK_LEADS.find(
        (r) => r.lead_id === params.id && r.record_type === "inquiry",
      );
      if (!inquiry) return error(404, "not_found", "Lead not found");
      if (inquiry.status_code !== "closed")
        return error(409, "inquiry_open", "This inquiry is already open.");
      if (body.version !== inquiry.version)
        return error(409, "version_conflict", "This row changed. Refresh before retrying.");
      if (!body.reason?.trim()) return validation("reason", "Say why the inquiry is reopened");
      const status = body.status_code ?? "follow_up_needed";
      if ((status as string) === "closed")
        return validation("status_code", "Choose an open status");
      const other = MOCK_LEADS.find(
        (r) =>
          r.record_type === "inquiry" &&
          r.lead_id !== inquiry.lead_id &&
          r.status_code !== "closed" &&
          r.email !== null &&
          r.email === inquiry.email,
      );
      if (other)
        return HttpResponse.json<ApiErrorBody>(
          {
            error: {
              code: "open_inquiry_exists",
              message: "This sender already has an open inquiry. Work on that one instead.",
              details: [{ field: "inquiry_id", reason: other.lead_id }],
            },
          },
          { status: 409 },
        );
      Object.assign(inquiry, {
        version: inquiry.version + 1,
        status_code: status,
        close_outcome: null,
        lost_reason: null,
        next_action_date: body.next_action_date ?? businessDate(),
        next_action: "request_clinic_name",
        pending_projection: true,
      } satisfies Partial<LeadRow>);
      return HttpResponse.json(inquiry);
    },
  ),

  // Confirmation, with the API's evidence rules (SNX-74). Seed inquiries have no recorded question/reply pair, so
  // email evidence is never faked into a success. A booking is checked against the mock's own meetings: its
  // booking_event_id must be one of this inquiry's bookings whose form named a clinic.
  http.post<{ id: string }, Partial<Confirmation>>(
    api("/inquiries/:id/confirm-clinic"),
    async ({ params, request }) => {
      if (!mockSessionUser()) return unauthorized();
      const body = await request.json();
      const inquiry = MOCK_LEADS.find(
        (r) => r.lead_id === params.id && r.record_type === "inquiry",
      );
      if (!inquiry) return error(404, "not_found", "Lead not found");
      const byMessages = Boolean(body.question_message_id && body.reply_message_id);
      if (byMessages === Boolean(body.booking_event_id))
        return error(
          422,
          "invalid_evidence",
          "Give either a question and reply, or a booking, as evidence",
        );
      if (byMessages)
        return error(
          422,
          "invalid_evidence",
          "Load persisted question/reply evidence through the real API to confirm this inquiry.",
        );
      if (body.version !== inquiry.version)
        return error(409, "version_conflict", "This row changed. Refresh it before retrying.");
      const booking = (MOCK_MEETINGS[inquiry.lead_id] ?? []).find(
        (m) => m.booking_event_id === body.booking_event_id && m.proposed_clinic_name,
      );
      if (!booking)
        return error(
          422,
          "invalid_evidence",
          "Select a booking by this inquiry's invitee whose form names a clinic",
        );
      const name = body.clinic_name?.trim();
      if (!name || !body.reason?.trim())
        return error(
          422,
          "invalid_evidence",
          "A complete source identity, name and reason are required",
        );
      const existing = body.clinic_id
        ? MOCK_LEADS.find((r) => r.lead_id === body.clinic_id && r.record_type === "clinic")
        : undefined;
      if (body.clinic_id && !existing) return error(404, "not_found", "Clinic not found");
      const clinicId = existing?.lead_id ?? crypto.randomUUID();
      const clinic: LeadRow = existing ?? {
        lead_id: clinicId,
        record_type: "clinic",
        clinic_id: clinicId,
        clinic_name: name,
        clinic_name_state: "confirmed",
        contact_person: inquiry.contact_person ?? null,
        contact_number: inquiry.contact_number ?? null,
        email: inquiry.email ?? null,
        status_code: inquiry.status_code,
        next_action_date: inquiry.next_action_date,
        last_contact_at: inquiry.last_contact_at ?? null,
        channels: inquiry.channels,
        version: 1,
        pending_projection: true,
        next_meeting_at: inquiry.next_meeting_at ?? null,
      };
      // The inquiry closes and leaves the lists; its meetings now belong to the clinic.
      MOCK_LEADS.splice(MOCK_LEADS.indexOf(inquiry), 1, ...(existing ? [] : [clinic]));
      MOCK_MEETINGS[clinicId] = [
        ...(MOCK_MEETINGS[clinicId] ?? []),
        ...(MOCK_MEETINGS[inquiry.lead_id] ?? []).map((m) => ({
          ...m,
          proposed_clinic_name: null,
        })),
      ];
      delete MOCK_MEETINGS[inquiry.lead_id];
      return HttpResponse.json({ ...clinic, reevaluation_job_id: crypto.randomUUID() });
    },
  ),

  http.get<{ leadId: string }, never, MeetingsPage | ApiErrorBody>(
    api("/leads/:leadId/meetings"),
    async ({ params }) => {
      await delay(300);
      if (!mockSessionUser()) return unauthorized();
      const failure = await readFailure();
      if (failure) return failure;
      const lead = MOCK_LEADS.find((r) => r.lead_id === params.leadId);
      if (!lead) return error(404, "not_found", "Lead not found");
      return HttpResponse.json({
        ...page([]),
        lead_id: lead.lead_id,
        clinic_id: lead.clinic_id,
        items: MOCK_MEETINGS[lead.lead_id] ?? [],
      });
    },
  ),

  http.get<{ id: string }, never, ClinicMatchesPage | ApiErrorBody>(
    api("/inquiries/:id/clinic-matches"),
    async ({ params }) => {
      await delay(300);
      if (!mockSessionUser()) return unauthorized();
      const failure = await readFailure();
      if (failure) return failure;
      if (!MOCK_LEADS.some((r) => r.lead_id === params.id && r.record_type === "inquiry"))
        return error(404, "not_found", "Lead not found");
      return HttpResponse.json({ items: MOCK_CLINIC_MATCHES[params.id] ?? [] });
    },
  ),
  http.post(api("/auth/login"), async ({ request }) => {
    const body = (await request.json()) as { email?: string; password?: string };
    await delay(300);
    if (body.email !== MOCK_CREDENTIALS.email || body.password !== MOCK_CREDENTIALS.password) {
      return error(401, "invalid_credentials", "Invalid email or password");
    }
    setMockSession(MOCK_USER);
    return HttpResponse.json(MOCK_USER);
  }),

  // Matches the real API: logout needs no live session and always succeeds.
  http.post(api("/auth/logout"), () => {
    setMockSession(null);
    return new HttpResponse(null, { status: 204 });
  }),

  http.get(api("/auth/session"), () => {
    if (getMockScenario() === "session-expired") return unauthorized();
    const user = mockSessionUser();
    return user ? HttpResponse.json(user) : unauthorized();
  }),

  http.get(api("/leads/due"), async () => {
    await delay(300);
    if (!mockSessionUser()) return unauthorized();
    const failure = await readFailure();
    if (failure) return failure;
    return HttpResponse.json(page(getMockScenario() === "empty-due" ? [] : dueRows()));
  }),

  http.get<{ clinicId: string }, never, HistoryPage | ApiErrorBody>(
    api("/leads/:clinicId/history"),
    async ({ params }) => {
      await delay(300);
      if (!mockSessionUser()) return unauthorized();
      const failure = await readFailure();
      if (failure) return failure;
      const { clinicId } = params;
      const lead = MOCK_LEADS.find((row) => row.lead_id === clinicId);
      if (!lead) {
        return error(404, "not_found", "Lead not found");
      }
      // As the API: messages link to open inquiries only, so a closed inquiry shows none until it is reopened.
      const closedInquiry = lead.record_type === "inquiry" && lead.status_code === "closed";
      return HttpResponse.json({
        clinic_id: clinicId,
        items: closedInquiry ? [] : (MOCK_HISTORY[clinicId] ?? []),
        next_cursor: null,
      });
    },
  ),

  // Mirrors the real upload's refusals and replay rule. The real API replays on the file's SHA-256;
  // the raw multipart body stands in for it here. The mock never parses the workbook: every accepted
  // upload returns the same synthetic batch. The body is read as text rather than request.formData()
  // because undici's multipart parser rejects its own File objects under Vitest's jsdom environment.
  http.post(api("/imports"), async ({ request }) => {
    await delay(300);
    const failure = await readFailure();
    if (failure) return failure;
    if (!mockSessionUser()) return unauthorized();
    const body = await request.text();
    const filename = /name="file"; filename="([^"]*)"/.exec(body)?.[1];
    if (filename === undefined) return validation("file", "Field required");
    if (!filename.toLowerCase().endsWith(".xlsx"))
      return error(422, "unsupported_file_type", "Upload the lead workbook as an .xlsx file");
    // The boundary differs per request, so drop it before comparing bodies.
    const boundary = body.slice(0, body.indexOf("\r\n"));
    const fingerprint = body.split(boundary).join("");
    const replayed = mockUploadedFiles.has(fingerprint);
    mockUploadedFiles.add(fingerprint);
    return HttpResponse.json(
      { batch_id: mockImport.batch_id, state: mockImport.state, replayed },
      { status: 202 },
    );
  }),

  http.get<{ batchId: string }>(api("/imports/:batchId"), async ({ params }) => {
    await delay(300);
    if (!mockSessionUser()) return unauthorized();
    if (params.batchId !== mockImport.batch_id)
      return error(404, "not_found", "Import batch not found");
    return HttpResponse.json(mockImport);
  }),

  // Simplified decision: marks rows accepted or rejected. For create_clinic over rows whose phones
  // differ it opens a contact_number review, as the real API does for any disagreeing field. It refuses what
  // the API refuses (SNX-66): a blank reason, rows from elsewhere, a link without a known clinic, and rows that
  // spell the clinic name differently without a chosen clinic_name.
  http.post<{ batchId: string }, ImportDecisionRequest>(
    api("/imports/:batchId/decisions"),
    async ({ params, request }) => {
      await delay(300);
      if (!mockSessionUser()) return unauthorized();
      if (params.batchId !== mockImport.batch_id)
        return error(404, "not_found", "Import batch not found");
      const body = await request.json();
      if (!body.reason?.trim()) return validation("reason", "reason must not be blank");
      const rows = mockImport.rows.filter((row) => body.import_row_ids.includes(row.import_row_id));
      if (rows.length !== body.import_row_ids.length)
        return error(422, "rows_not_in_batch", "Every row must belong to this import batch");
      if (rows.some((row) => row.result !== "needs_review")) {
        return error(
          409,
          "row_already_decided",
          "Some rows were already decided; reload the import",
        );
      }
      if (body.action === "link_clinic") {
        if (!body.clinic_id)
          return validation("clinic_id", "clinic_id is required for link_clinic");
        const known =
          MOCK_LEADS.some((lead) => lead.clinic_id === body.clinic_id) ||
          mockImport.rows.some((row) => row.clinic_id === body.clinic_id);
        if (!known) return error(422, "unknown_clinic", "The selected clinic does not exist");
      }
      const names = new Set(rows.map((row) => row.proposed_fields?.clinic_name).filter(Boolean));
      if (body.action === "create_clinic" && !body.clinic_name && names.size > 1)
        return HttpResponse.json<ApiErrorBody>(
          {
            error: {
              code: "clinic_name_conflict",
              message: "The rows name the clinic differently; choose the clinic name",
              details: [{ field: "clinic_name", reason: "rows_disagree" }],
            },
          },
          { status: 422 },
        );
      const clinicId = body.clinic_id ?? crypto.randomUUID();
      for (const row of rows) {
        row.result = body.action === "reject" ? "rejected" : "accepted";
        row.clinic_id = body.action === "reject" ? null : clinicId;
        row.match_basis =
          body.action === "reject"
            ? null
            : body.action === "link_clinic"
              ? "staff_link"
              : "staff_new_clinic";
        row.reasons = body.action === "reject" ? ["rejected_by_staff"] : [];
        row.candidates = [];
        row.review_group = null;
      }
      const phones = new Set(
        rows.map((row) => row.proposed_fields?.contact_number).filter(Boolean),
      );
      if (body.action === "create_clinic" && phones.size > 1) {
        mockImport.field_reviews.push({
          review_id: crypto.randomUUID(),
          clinic_id: clinicId,
          field_name: "contact_number",
          state: "unresolved",
          resolved_value: null,
          current_value: null,
          clinic_version: 1,
          candidate_rows: rows.map((row) => ({
            import_row_id: row.import_row_id,
            sheet: row.sheet,
            row: row.row,
            value: row.proposed_fields?.contact_number ?? null,
          })),
        });
      }
      // Like the real API, a row still in review shows the clinic its decided candidate rows now belong to,
      // so staff can link the rest of the group there instead of creating the clinic twice.
      if (body.action !== "reject") {
        const decided = new Set(rows.map((row) => row.import_row_id));
        const clinicName =
          body.action === "create_clinic"
            ? (body.clinic_name ?? rows[0]?.proposed_fields?.clinic_name ?? null)
            : null;
        for (const row of mockImport.rows) {
          for (const candidate of row.candidates) {
            if (candidate.import_row_id && decided.has(candidate.import_row_id)) {
              candidate.clinic_id = clinicId;
              candidate.clinic_name = clinicName;
            }
          }
        }
      }
      for (const row of rows) row.proposed_fields = null;
      recountMockImport();
      return HttpResponse.json(mockImport);
    },
  ),

  http.post<{ reviewId: string }, FieldReviewResolution>(
    api("/imports/field-reviews/:reviewId/resolve"),
    async ({ params, request }) => {
      await delay(300);
      if (!mockSessionUser()) return unauthorized();
      const review = mockImport.field_reviews.find((item) => item.review_id === params.reviewId);
      if (!review) return error(404, "not_found", "Field review not found");
      if (review.state === "resolved") {
        return error(
          409,
          "review_already_resolved",
          "This field review was already resolved; reload the import",
        );
      }
      const body = await request.json();
      if (!body.reason?.trim()) return validation("reason", "reason must not be blank");
      if (body.clinic_version !== review.clinic_version) {
        return error(409, "version_conflict", "This row changed. Refresh it before retrying.");
      }
      const value = body.value?.trim() || null;
      review.state = "resolved";
      review.resolved_value = value;
      if (value !== review.current_value && review.clinic_version !== null) {
        review.current_value = value;
        review.clinic_version += 1;
      }
      recountMockImport();
      return HttpResponse.json(review);
    },
  ),

  http.get(api("/leads"), async ({ request }) => {
    await delay(300);
    if (!mockSessionUser()) return unauthorized();
    const failure = await readFailure();
    if (failure) return failure;
    if (getMockScenario() === "no-results") return HttpResponse.json(page([]));
    const params = new URL(request.url).searchParams;
    const status = params.get("status") as StatusCode | null;
    const q = params.get("q")?.trim().toLowerCase();
    const items = MOCK_LEADS.filter((lead) => {
      if (status && lead.status_code !== status) return false;
      if (
        params.get("next_action_date") &&
        lead.next_action_date !== params.get("next_action_date")
      )
        return false;
      if (!q) return true;
      return [lead.clinic_name, lead.contact_person, lead.email, lead.contact_number].some(
        (value) => value?.toLowerCase().includes(q),
      );
    });
    return HttpResponse.json(page(items));
  }),
];
