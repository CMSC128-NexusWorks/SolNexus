// Display rules for the analytics page (gold-analytics-v1.md). A null number is unknown, never zero: every formatter
// returns "—" for it, and the components say why the value is missing.
import type { FunnelStage, JourneyChannel, Kpi, KpiMetric, SpeedBucket } from "@/lib/api/types";

const LOCALE = "en-PH";

export function formatCount(value: number | null | undefined) {
  return value == null ? "—" : new Intl.NumberFormat(LOCALE).format(value);
}

/** 0.625 -> "63%". */
export function formatPercent(value: number | null | undefined) {
  return value == null
    ? "—"
    : new Intl.NumberFormat(LOCALE, { style: "percent", maximumFractionDigits: 0 }).format(value);
}

/** 5400 seconds -> "1.5 h"; under an hour -> "45 min". */
export function formatDuration(seconds: number | null | undefined) {
  if (seconds == null) return "—";
  if (seconds < 3600) return `${Math.max(1, Math.round(seconds / 60))} min`;
  const hours = seconds / 3600;
  return `${hours < 10 ? hours.toFixed(1) : Math.round(hours)} h`;
}

/** Pesos, compact for large values: 1050000 -> "₱1.05M". Always shown with an "illustrative" label by callers. */
export function formatPhp(value: number | null | undefined, compact = true) {
  if (value == null) return "—";
  return new Intl.NumberFormat(LOCALE, {
    style: "currency",
    currency: "PHP",
    notation: compact && value >= 100_000 ? "compact" : "standard",
    maximumFractionDigits: compact && value >= 100_000 ? 2 : 0,
  }).format(value);
}

export function formatKpiValue(kpi: Pick<Kpi, "unit">, value: number | null) {
  switch (kpi.unit) {
    case "ratio":
      return formatPercent(value);
    case "business_hours":
      return value == null ? "—" : formatDuration(value * 3600);
    case "php_illustrative":
      return formatPhp(value);
    default:
      return formatCount(value);
  }
}

/** The change from the previous period, in the KPI's own unit (ratios in percentage points). */
export function formatKpiDelta(kpi: Kpi) {
  if (kpi.current_value == null || kpi.previous_value == null) return null;
  const change = kpi.current_value - kpi.previous_value;
  const sign = change > 0 ? "+" : change < 0 ? "−" : "±";
  const size = Math.abs(change);
  switch (kpi.unit) {
    case "ratio":
      return `${sign}${Math.round(size * 100)} pts`;
    case "business_hours":
      return `${sign}${size.toFixed(1)} h`;
    case "php_illustrative":
      return `${sign}${formatPhp(size)}`;
    default:
      return `${sign}${formatCount(size)}`;
  }
}

export const KPI_LABELS: Record<KpiMetric, { label: string; help: string }> = {
  new_leads: { label: "New leads", help: "First contacts or bookings in the period" },
  median_first_response_hours: {
    label: "Median first reply",
    help: "Business hours until SolTech first answered a new lead",
  },
  share_within_target: {
    label: "Answered within target",
    help: "Customer messages answered within the business-hours target",
  },
  demo_booking_rate: { label: "Booked a demo", help: "New leads that booked a demo" },
  win_rate: { label: "Win rate", help: "Leads closed in the period that were won" },
  revenue_won_php: {
    label: "Revenue won (illustrative)",
    help: "Won clinics × the configured deal value; not real contract amounts",
  },
};

export const STAGE_LABELS: Record<FunnelStage, string> = {
  contacted: "Contacted",
  demo_booked: "Demo booked",
  demo_held: "Demo held",
  proposal_sent: "Proposal sent",
  won: "Won",
};

export const BUCKET_LABELS: Record<SpeedBucket, string> = {
  under_1h: "Under 1 hour",
  "1h_to_4h": "1–4 hours",
  "4h_to_1_business_day": "4 hours – 1 business day",
  over_1_business_day: "Over 1 business day",
  no_reply: "No reply",
};

export const CHANNEL_LABELS: Record<JourneyChannel | "imported", string> = {
  all: "All channels",
  calendly: "Demo booking (Calendly)",
  email: "Email inquiry",
  outreach: "SolTech outreach",
  imported: "Imported from workbook",
};

export const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** "30 Nov" for an ISO week start (a date, read in Manila like every business date). */
export function formatShortWeek(isoDate: string) {
  return new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  }).format(new Date(`${isoDate}T00:00:00Z`));
}
