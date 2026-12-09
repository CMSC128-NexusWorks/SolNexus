// Types for the proposed Phase 1 API (`/api/v1`).
// Source of truth: docs/contracts/phase1-data-api-v1.md and
// docs/contracts/fixtures/phase1-api-examples-v1.json. Update both sides together.

export type StatusCode =
  "contacted" | "proposal_sent" | "awaiting_demo" | "follow_up_needed" | "closed";

export const STATUS_LABELS: Record<StatusCode, string> = {
  contacted: "Contacted",
  proposal_sent: "Proposal sent",
  awaiting_demo: "Awaiting demo",
  follow_up_needed: "Follow-up needed",
  closed: "Closed",
};

/**
 * Closing records an outcome (docs/contracts/gold-analytics-v1.md, Product Owner December 8, 2026): won or lost, and
 * why a lead was lost. Only a confirmed clinic can be won; an inquiry is closed as lost.
 */
export type CloseOutcome = "won" | "lost";
export type LostReason =
  "no_response" | "not_interested" | "price" | "chose_competitor" | "duplicate" | "other";

export const CLOSE_OUTCOME_LABELS: Record<CloseOutcome, string> = { won: "Won", lost: "Lost" };
export const LOST_REASON_LABELS: Record<LostReason, string> = {
  no_response: "No response",
  not_interested: "Not interested",
  price: "Price",
  chose_competitor: "Chose a competitor",
  duplicate: "Duplicate",
  other: "Other",
};

/**
 * AI conversation insight (FR-13, docs/contracts/conversation-enrichment-v1.md): a suggestion read from the lead's most
 * recently active email thread, never staff-verified. Label it so wherever it is shown.
 */
export type InsightUrgency = "low" | "medium" | "high";
export type Objection =
  | "price"
  | "timing"
  | "missing_feature"
  | "competitor"
  | "data_migration"
  | "internet_reliability"
  | "needs_approval";
export const OBJECTION_LABELS: Record<Objection, string> = {
  price: "Price",
  timing: "Timing",
  missing_feature: "Missing feature",
  competitor: "Competitor",
  data_migration: "Migrating old records",
  internet_reliability: "Internet reliability",
  needs_approval: "Needs approval",
};
export interface LeadInsight {
  summary: string;
  urgency: InsightUrgency | null;
  intent: string | null;
  topic: string | null;
  objections: Objection[];
  pain_points: string[];
  sentiment: string | null;
  suggested_next_step: string | null;
  /** Lineage: which model and instruction version wrote it. */
  provider: string | null;
  model: string | null;
  prompt_version: string | null;
  generated_at: string | null;
}

export type Channel = "gmail";

export type RecordType = "clinic" | "inquiry";

export type ClinicNameState = "confirmed" | "unknown";

/** Lead follow-up signals (docs/contracts/lead-follow-up-v1.md): suggestions derived from evidence, never staff state. */
export type Intent = "demo_booked" | "email_inquiry";
export type WaitingOn = "soltech" | "prospect";
export type SuggestedAction =
  | "demo_upcoming"
  | "demo_cancelled"
  | "demo_follow_up"
  | "reply_owed"
  | "suggest_close"
  | "prospect_quiet";

/** One row in Due today, Needs clinic name or All leads. */
export interface LeadRow {
  lead_id: string;
  record_type: RecordType;
  clinic_id: string | null;
  /** Null when `clinic_name_state` is "unknown"; render "Clinic name unknown", never a blank cell. */
  clinic_name: string | null;
  clinic_name_state: ClinicNameState;
  contact_person?: string | null;
  contact_number?: string | null;
  email?: string | null;
  /** Null means unknown. */
  status_code: StatusCode | null;
  /** Set only on a closed lead; null on clinics closed before outcomes existed. */
  close_outcome?: CloseOutcome | null;
  /** Set only when `close_outcome` is "lost". */
  lost_reason?: LostReason | null;
  /** ISO date (YYYY-MM-DD) in the Asia/Manila business calendar. */
  next_action_date: string | null;
  /**
   * For an inquiry: "request_clinic_name" (email to ask), or "confirm_proposed_name" when a demo booking's form
   * proposed a clinic name that staff can confirm (SNX-74).
   */
  next_action?: "request_clinic_name" | "confirm_proposed_name" | null;
  next_step?: string | null;
  /** Most recent linked interaction topic, a suggestion distinct from the operational next step. */
  latest_topic?: string | null;
  /** UTC instant; null when no linked interaction has a trustworthy event time. */
  last_contact_at?: string | null;
  channels?: Channel[];
  /** Required optimistic-concurrency token; send unchanged on every row edit. */
  version: number;
  /** True when a staff edit is visible before the next silver refresh. */
  pending_projection?: boolean;
  calling_notes?: string | null;
  person_spoken_to?: string | null;
  region?: string | null;
  province?: string | null;
  municipality?: string | null;
  address?: string | null;
  /** Staff-entered channel/source for a manually created outbound clinic. */
  discovery_source?: string | null;
  // --- SNX-74, docs/contracts/google-calendar-v1.md "API and dashboard" ---
  /** UTC instant of the next non-cancelled meeting; read live, so a revoked identity link hides it at once. */
  next_meeting_at?: string | null;
  /** Follow-up signals as of `published_at`; null before the lead's first silver publication. */
  intent?: Intent | null;
  waiting_on?: WaitingOn | null;
  suggested_action?: SuggestedAction | null;
  /**
   * Inquiry rows only: what the prospect typed into the booking form. A proposal, never the clinic name: render it
   * labelled as coming from the booking form, and keep `clinic_name` null until staff confirm.
   */
  proposed_clinic_name?: string | null;
  proposed_contact_person?: string | null;
  proposed_contact_number?: string | null;
  proposal_source?: "booking_form" | null;
  /** AI insight as of the last silver publication, or null (FR-13). A suggestion, never staff-verified. */
  insight?: LeadInsight | null;
}

/**
 * What `POST /inquiries/{id}/close` returns. The inquiry leaves the open-work lists but stays in All leads as a closed
 * lead (SNX-83); read its row from `GET /leads/{id}`.
 */
export interface ClosedInquiry {
  lead_id: string;
  record_type: "inquiry";
  version: number;
  state: "closed";
  status_code: "closed";
  close_outcome: "lost";
  lost_reason: LostReason;
  closed_at: string;
}

/**
 * `POST /inquiries/{id}/reopen` (SNX-83): reopen an inquiry closed as lost. The reason is required; the status defaults
 * to follow-up needed and the follow-up date to today (Manila). Answers the reopened lead row, or `409
 * open_inquiry_exists` with the sender's open inquiry id in `details[0].reason`.
 */
export interface InquiryReopen {
  version: number;
  reason: string;
  status_code?: Exclude<StatusCode, "closed">;
  next_action_date?: string;
}

/** One calendar meeting of a lead (GET /leads/{lead_id}/meetings). No titles, guests, links or addresses. */
export interface Meeting {
  meeting_id: string;
  status: "scheduled" | "tentative" | "cancelled";
  /** UTC instants; a cancelled meeting keeps the time it was cancelled from. */
  starts_at: string | null;
  ends_at: string | null;
  event_timezone: string | null;
  booked_at: string | null;
  last_changed_at: string | null;
  reschedule_count: number;
  /** Suggestion from Calendly markers; not evidence. */
  is_calendly: boolean;
  /** The stored booking version carrying the form's answers: the evidence confirm-clinic accepts. */
  booking_event_id: string | null;
  /** On an inquiry's meetings only: the form's clinic name for that booking. */
  proposed_clinic_name: string | null;
}

export interface MeetingsPage extends Publication {
  lead_id: string;
  clinic_id: string | null;
  /** Upcoming first (earliest first), then the rest (latest first), cancelled included. */
  items: Meeting[];
  next_cursor: string | null;
}

/** Why an existing clinic may be the inquiry (the import's candidates-v1 rules). */
export type ClinicMatchBasis = "shared_email" | "exact_name" | "similar_name" | "shared_phone";

export interface ClinicMatch {
  clinic_id: string;
  clinic_name: string;
  version: number;
  basis: ClinicMatchBasis[];
}

/** GET /inquiries/{inquiry_id}/clinic-matches: suggestions only, strongest first, at most 20. */
export interface ClinicMatchesPage {
  items: ClinicMatch[];
}

/** Freshness metadata returned with lead lists. */
export interface Publication {
  /** Response time. */
  as_of: string;
  /** Last successful silver publication, not the latest connector poll. */
  published_at: string | null;
}

export interface LeadsPage extends Publication {
  items: LeadRow[];
  next_cursor: string | null;
}

export interface PipelineStatus extends Publication {
  last_run_status: "running" | "retrying" | "succeeded" | "failed" | null;
  is_stale: boolean;
  stale_after_minutes: number;
  pipelines: {
    // One row per pipeline, even before its first run. conversation_enrich and gold_publish are the Phase 2
    // AI-insight and analytics pipelines (December 8, 2026).
    pipeline:
      | "gmail_ingest"
      | "calendar_ingest"
      | "silver_publish"
      | "conversation_enrich"
      | "gold_publish";
    last_run_status: PipelineStatus["last_run_status"];
    last_run_started_at: string | null;
    last_run_finished_at: string | null;
    last_succeeded_at: string | null;
    last_succeeded_data_as_of: string | null;
  }[];
}

export interface LeadsQuery {
  status?: StatusCode;
  q?: string;
  limit?: number;
  cursor?: string;
  next_action_date?: string;
}

export interface Interaction {
  raw_message_id: string;
  channel: Channel;
  direction: "inbound" | "outbound";
  event_at: string | null;
  excerpt?: string | null;
  /** Derived suggestion, not staff-confirmed. */
  topic: string | null;
  /** Derived suggestion, not staff-confirmed. */
  derived_status_code: StatusCode | null;
  source_account_id?: string;
  source_message_id?: string;
  source_thread_id?: string | null;
  staff_email?: string | null;
}

export interface HistoryPage {
  clinic_id: string | null;
  lead_id?: string;
  items: Interaction[];
  next_cursor: string | null;
}

export interface StaffUser {
  user_id: string;
  email: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    details: { field?: string; reason?: string; message?: string }[];
  };
}

// Legacy workbook import (FR-02, SNX-28): POST /imports, GET /imports/{batch_id},
// POST /imports/{batch_id}/decisions, POST /imports/field-reviews/{review_id}/resolve.

export type ImportBatchState = "processing" | "needs_review" | "completed" | "failed";

export type ImportRowOutcome = "accepted" | "needs_review" | "rejected" | "skipped";

/** Why an accepted row points at its clinic. */
export type ImportMatchBasis = "new_clinic" | "prior_import" | "staff_new_clinic" | "staff_link";

/** Why a row was paired with another row or clinic. Candidates only suggest; staff decide. */
export type CandidateBasis =
  "exact_name" | "similar_name" | "shared_email" | "shared_phone" | "prior_import";

/** 202 response to an upload. */
export interface ImportAccepted {
  batch_id: string;
  state: ImportBatchState;
  /** True when this exact file was imported before; the earlier batch is returned unchanged. */
  replayed: boolean;
}

export interface ImportCounts {
  created_clinics: number;
  accepted_rows: number;
  needs_review_rows: number;
  rejected_rows: number;
  skipped_rows: number;
}

/**
 * Another import row (import_row_id, sheet, row) or an existing clinic (clinic_id, clinic_name). The row
 * is from this upload or from an earlier upload still awaiting review. Once that row is accepted,
 * clinic_id and clinic_name name its clinic, so the rest of the group can be linked to it.
 */
export interface ImportRowCandidate {
  import_row_id: string | null;
  sheet: string | null;
  row: number | null;
  clinic_id: string | null;
  clinic_name: string | null;
  basis: CandidateBasis[];
}

export interface ImportRowResult {
  import_row_id: string;
  sheet: string;
  row: number;
  result: ImportRowOutcome;
  clinic_id: string | null;
  match_basis: ImportMatchBasis | null;
  /** Safe codes such as "missing_facility" or "invalid_email"; empty unless rejected. */
  reasons: string[];
  /** Safe codes such as "unmapped_status" or "numeric_contact_number". */
  warnings: string[];
  /** Rows sharing a review_group are decided together. */
  review_group: string | null;
  candidates: ImportRowCandidate[];
  /** Only for needs_review rows: the values a decision would import. */
  proposed_fields: Record<string, string> | null;
}

export interface FieldReview {
  review_id: string;
  clinic_id: string | null;
  field_name: string;
  state: "unresolved" | "resolved";
  resolved_value: string | null;
  /** The clinic's value now; it may be a dashboard edit made after the review opened. */
  current_value: string | null;
  /** Send back when resolving; the API answers 409 version_conflict if the clinic changed since. */
  clinic_version: number | null;
  candidate_rows: { import_row_id: string; sheet: string; row: number; value: string | null }[];
}

export interface ImportResult {
  batch_id: string;
  state: ImportBatchState;
  original_filename: string;
  uploaded_at: string;
  counts: ImportCounts;
  rows: ImportRowResult[];
  field_reviews: FieldReview[];
}

export interface ImportDecisionRequest {
  import_row_ids: string[];
  action: "create_clinic" | "link_clinic" | "reject";
  /** Required for link_clinic only. */
  clinic_id?: string;
  /** create_clinic only; required when the rows spell the clinic name differently. */
  clinic_name?: string;
  reason: string;
}

export interface FieldReviewResolution {
  /** A candidate value, a corrected value, or null to leave the field empty. */
  value: string | null;
  reason: string;
  /** The review's clinic_version as loaded. */
  clinic_version: number;
}

// --- Gold analytics (FR-15, docs/contracts/gold-analytics-v1.md "API") ---

/** Gold's publication: when it was swapped in, and the silver snapshot (`as_of`) its numbers describe. */
export interface AnalyticsPublication {
  published_at: string | null;
  as_of: string | null;
  last_run_status: PipelineStatus["last_run_status"];
  is_stale: boolean;
  stale_after_minutes: number;
}

/** The settings gold was built with (gold.build_info). `deal_value_php` is illustrative, never real revenue. */
export interface AnalyticsSettings {
  as_of: string;
  built_at: string;
  business_timezone: string;
  business_day_start_hour: number;
  business_day_end_hour: number;
  /** ISO weekday of the last business day (6 = Saturday). */
  business_last_isodow: number;
  response_target_business_hours: number;
  deal_value_php: number;
  speed_to_lead_maturity_days: number;
  kpi_period_days: number;
}

export type KpiMetric =
  | "new_leads"
  | "median_first_response_hours"
  | "share_within_target"
  | "demo_booking_rate"
  | "win_rate"
  | "revenue_won_php";
export interface Kpi {
  metric: KpiMetric;
  unit: "count" | "business_hours" | "ratio" | "php_illustrative";
  higher_is_better: boolean;
  /** Null means unknown (e.g. no leads in the period), never zero. */
  current_value: number | null;
  previous_value: number | null;
}

export type FunnelStage = "contacted" | "demo_booked" | "demo_held" | "proposal_sent" | "won";
/** First-touch channel of a lead journey; "all" is every channel together. */
export type JourneyChannel = "all" | "calendly" | "email" | "outreach";
export interface FunnelRow {
  channel: JourneyChannel;
  stage_number: number;
  stage: FunnelStage;
  /** Leads of the window's cohorts that reached this stage or beyond. */
  reached: number;
  rate_of_cohort: number | null;
  rate_from_previous: number | null;
}
export interface ChannelComparison {
  channel: Exclude<JourneyChannel, "all">;
  leads: number;
  demo_booked: number;
  won: number;
  demo_booking_rate: number | null;
  win_rate: number | null;
}
export type SpeedBucket =
  "under_1h" | "1h_to_4h" | "4h_to_1_business_day" | "over_1_business_day" | "no_reply";
export interface SpeedToLeadRow {
  bucket_order: number;
  bucket: SpeedBucket;
  channel: JourneyChannel;
  /** Mature journeys only: closed, or first contact at least the maturity period ago. */
  journeys: number;
  won: number;
  lost: number;
  win_rate: number | null;
}
export interface LostReasonCount {
  lost_reason: LostReason | null;
  journeys: number;
}
export interface ObjectionCount {
  objection: Objection;
  journeys: number;
  lost_journeys: number;
  won_journeys: number;
  open_journeys: number;
}
export interface HeatmapCell {
  /** ISO weekday, 1 = Monday, in the business timezone. */
  isodow: number;
  hour: number;
  first_contacts: number;
  inbound_messages: number;
}
export interface CoverageCheck {
  check_name: string;
  description: string;
  affected: number;
}
export interface AnalyticsOverview {
  publication: AnalyticsPublication;
  /** True only on the synthetic demo stack: show a "Demo data (synthetic)" badge. */
  is_demo_data: boolean;
  /** Null until gold's first publication; every list is then empty. */
  settings: AnalyticsSettings | null;
  window_start_month: string | null;
  kpis: Kpi[];
  kpi_period: { period_start: string; period_end: string; previous_start: string } | null;
  funnel: FunnelRow[];
  channels: ChannelComparison[];
  speed_to_lead: SpeedToLeadRow[];
  lost_reasons: LostReasonCount[];
  objections: ObjectionCount[];
  heatmap: HeatmapCell[];
  coverage: CoverageCheck[];
}
export interface ResponseTimeWeek {
  week_start: string;
  channel: JourneyChannel;
  turns: number;
  answered: number;
  unanswered: number;
  median_business_seconds: number | null;
  p90_business_seconds: number | null;
  median_wall_seconds: number | null;
  p90_wall_seconds: number | null;
  share_within_target: number | null;
  target_business_seconds: number;
}
export interface ResponseTimesPage {
  publication: AnalyticsPublication;
  items: ResponseTimeWeek[];
}
export interface AtRiskLead {
  record_type: RecordType;
  lead_id: string;
  /** Null for an inquiry whose clinic name is still unknown. */
  display_name: string | null;
  contact_person: string | null;
  channel: JourneyChannel | "imported";
  current_stage: FunnelStage;
  waiting_since: string;
  waited_business_seconds: number;
  waited_wall_seconds: number;
  target_business_seconds: number;
  /** Illustrative (the configured deal value), never a quoted price. */
  illustrative_value_php: number;
}
export interface AtRiskPage {
  publication: AnalyticsPublication;
  items: AtRiskLead[];
}
