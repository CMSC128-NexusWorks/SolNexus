// Synthetic gold analytics for the mock API (FR-15). Shapes follow docs/contracts/gold-analytics-v1.md "API" and the
// analytics_* examples in docs/contracts/fixtures/phase1-api-examples-v1.json. Every number is invented and
// deterministic: the story (replies got faster halfway through, and faster replies win more deals) is designed in,
// just like the demo dataset's, and the dashboard labels it "Demo data (synthetic)".
import type {
  AnalyticsOverview,
  AnalyticsPublication,
  AtRiskLead,
  ChannelComparison,
  FunnelRow,
  FunnelStage,
  HeatmapCell,
  JourneyChannel,
  LostReason,
  ResponseTimeWeek,
  SpeedBucket,
  SpeedToLeadRow,
} from "@/lib/api/types";

const STAGES: FunnelStage[] = ["contacted", "demo_booked", "demo_held", "proposal_sent", "won"];
const COHORT_MONTHS = 12;
const TARGET_SECONDS = 4 * 3600;

/** One cohort month's stage counts, monotonic by construction. Index 11 is this month, 0 eleven months ago. */
function cohort(channel: Exclude<JourneyChannel, "all">, index: number): number[] {
  const improved = index >= 6; // replies got faster in the second half (see the response-time trend)
  // Recent cohorts are still in progress: fewer of them have reached the late stages yet.
  const maturity = index === 11 ? 0.15 : index === 10 ? 0.5 : 1;
  let stages: number[];
  if (channel === "calendly") {
    const leads = 7 + Math.round(index * 0.6);
    stages = [
      leads,
      leads,
      leads * 0.82,
      leads * 0.55 * maturity,
      leads * (improved ? 0.3 : 0.19) * maturity,
    ];
  } else if (channel === "email") {
    const leads = 8 + Math.round(index * 0.5);
    const booked = leads * (improved ? 0.4 : 0.22);
    stages = [
      leads,
      booked,
      booked * 0.85,
      booked * 0.7 * maturity,
      booked * (improved ? 0.42 : 0.3) * maturity,
    ];
  } else {
    stages = [2, index % 3 === 0 ? 1 : 0, index % 3 === 0 ? 1 : 0, 0, index === 4 ? 1 : 0];
  }
  const rounded = stages.map(Math.round);
  for (let i = 1; i < rounded.length; i++) rounded[i] = Math.min(rounded[i], rounded[i - 1]);
  return rounded;
}

function ratio(numerator: number, denominator: number | undefined) {
  return denominator ? Math.round((numerator / denominator) * 10_000) / 10_000 : null;
}

/** The window's funnel, summed like the API does: counts over the last `months` cohorts, rates from the sums. */
function funnel(months: number): FunnelRow[] {
  const channels = ["calendly", "email", "outreach"] as const;
  const sums: Record<string, number[]> = { all: [0, 0, 0, 0, 0] };
  for (const channel of channels) {
    sums[channel] = [0, 0, 0, 0, 0];
    for (let index = COHORT_MONTHS - months; index < COHORT_MONTHS; index++) {
      cohort(channel, index).forEach((count, stage) => {
        sums[channel][stage] += count;
        sums.all[stage] += count;
      });
    }
  }
  return (["all", ...channels] as JourneyChannel[]).flatMap((channel) =>
    STAGES.map((stage, i) => ({
      channel,
      stage_number: i + 1,
      stage,
      reached: sums[channel][i],
      rate_of_cohort: ratio(sums[channel][i], sums[channel][0]),
      rate_from_previous: i === 0 ? null : ratio(sums[channel][i], sums[channel][i - 1]),
    })),
  );
}

function channels(rows: FunnelRow[]): ChannelComparison[] {
  return (["calendly", "email", "outreach"] as const).map((channel) => {
    const reached = (stage: FunnelStage) =>
      rows.find((row) => row.channel === channel && row.stage === stage)?.reached ?? 0;
    const leads = reached("contacted");
    return {
      channel,
      leads,
      demo_booked: reached("demo_booked"),
      won: reached("won"),
      demo_booking_rate: ratio(reached("demo_booked"), leads),
      win_rate: ratio(reached("won"), leads),
    };
  });
}

// Mature journeys by first-reply speed: the faster SolTech answered, the more often the clinic signed.
const SPEED: [SpeedBucket, number, number][] = [
  ["under_1h", 34, 0.38],
  ["1h_to_4h", 29, 0.28],
  ["4h_to_1_business_day", 22, 0.18],
  ["over_1_business_day", 18, 0.11],
  ["no_reply", 9, 0],
];
function speedToLead(): SpeedToLeadRow[] {
  const share: Record<JourneyChannel, number> = {
    all: 1,
    calendly: 0.5,
    email: 0.45,
    outreach: 0.05,
  };
  return (["all", "calendly", "email"] as JourneyChannel[]).flatMap((channel) =>
    SPEED.map(([bucket, journeys, winRate], i) => {
      const n = Math.round(journeys * share[channel]);
      const won = Math.round(n * winRate);
      return {
        bucket_order: i + 1,
        bucket,
        channel,
        journeys: n,
        won,
        lost: n - won,
        win_rate: ratio(won, n),
      };
    }),
  );
}

const LOST_PER_MONTH: [LostReason, number][] = [
  ["no_response", 3.1],
  ["price", 1.3],
  ["chose_competitor", 0.8],
  ["not_interested", 0.7],
  ["duplicate", 0.2],
  ["other", 0.2],
];

/** Inbound first contacts and messages by Manila weekday and hour: busiest late morning, quiet on Sundays. */
function heatmap(): HeatmapCell[] {
  const cells: HeatmapCell[] = [];
  for (let isodow = 1; isodow <= 7; isodow++) {
    for (let hour = 0; hour < 24; hour++) {
      const dayWeight = isodow === 7 ? 0.15 : isodow === 6 ? 0.55 : 1;
      const hourWeight =
        hour >= 9 && hour <= 11
          ? 1
          : hour >= 13 && hour <= 16
            ? 0.8
            : hour >= 7 && hour <= 19
              ? 0.4
              : hour >= 20 && hour <= 22
                ? 0.2
                : 0.02;
      const messages = Math.round(48 * dayWeight * hourWeight + ((isodow * 7 + hour) % 3));
      cells.push({
        isodow,
        hour,
        first_contacts: Math.round(messages / 6),
        inbound_messages: messages,
      });
    }
  }
  return cells;
}

/** Weekly reply times: slow (about 8 business hours) until 13 weeks ago, then about 1.5 hours. */
function responseWeeks(weeks: number, asOf: Date): ResponseTimeWeek[] {
  const monday = new Date(asOf);
  monday.setUTCHours(0, 0, 0, 0);
  monday.setUTCDate(monday.getUTCDate() - ((monday.getUTCDay() + 6) % 7));
  const rows: ResponseTimeWeek[] = [];
  for (let back = weeks - 1; back >= 0; back--) {
    const start = new Date(monday);
    start.setUTCDate(start.getUTCDate() - back * 7);
    const improved = back < 13;
    const wobble = ((back * 37) % 11) / 10; // deterministic week-to-week noise, 0.0–1.0
    for (const [channel, speed, volume] of [
      ["all", 1, 1],
      ["calendly", 0.7, 0.5],
      ["email", 1.25, 0.45],
    ] as const) {
      const median = Math.round((improved ? 5400 : 28_800) * speed * (0.8 + 0.4 * wobble));
      const turns = Math.round((40 + (weeks - back) * 0.6) * volume);
      const unanswered = Math.round(turns * (improved ? 0.03 : 0.09));
      rows.push({
        week_start: start.toISOString().slice(0, 10),
        channel,
        turns,
        answered: turns - unanswered,
        unanswered,
        median_business_seconds: median,
        p90_business_seconds: Math.round(median * 3.1),
        median_wall_seconds: Math.round(median * 1.9),
        p90_wall_seconds: Math.round(median * 6.4),
        share_within_target:
          Math.round((improved ? 0.82 + 0.1 * wobble : 0.34 + 0.15 * wobble) * 100) / 100,
        target_business_seconds: TARGET_SECONDS,
      });
    }
  }
  return rows;
}

export function mockPublication(asOf: Date, built: boolean): AnalyticsPublication {
  return {
    published_at: built ? new Date(asOf.getTime() + 2 * 60_000).toISOString() : null,
    as_of: built ? asOf.toISOString() : null,
    last_run_status: built ? "succeeded" : null,
    is_stale: false,
    stale_after_minutes: 120,
  };
}

export type AnalyticsMockState = "normal" | "empty" | "insufficient";

export function mockOverview(
  months: number,
  asOf: Date,
  state: AnalyticsMockState,
): AnalyticsOverview {
  if (state === "empty") {
    return {
      publication: mockPublication(asOf, false),
      is_demo_data: true,
      settings: null,
      window_start_month: null,
      kpis: [],
      kpi_period: null,
      funnel: [],
      channels: [],
      speed_to_lead: [],
      lost_reasons: [],
      objections: [],
      heatmap: [],
      coverage: [],
    };
  }
  const start = new Date(Date.UTC(asOf.getUTCFullYear(), asOf.getUTCMonth() - (months - 1), 1));
  const day = 86_400_000;
  const base: AnalyticsOverview = {
    publication: mockPublication(asOf, true),
    is_demo_data: true,
    settings: {
      as_of: asOf.toISOString(),
      built_at: new Date(asOf.getTime() + 60_000).toISOString(),
      business_timezone: "Asia/Manila",
      business_day_start_hour: 8,
      business_day_end_hour: 18,
      business_last_isodow: 6,
      response_target_business_hours: 4,
      deal_value_php: 150_000,
      speed_to_lead_maturity_days: 30,
      kpi_period_days: 30,
    },
    window_start_month: start.toISOString().slice(0, 10),
    kpi_period: {
      period_start: new Date(asOf.getTime() - 30 * day).toISOString(),
      period_end: asOf.toISOString(),
      previous_start: new Date(asOf.getTime() - 60 * day).toISOString(),
    },
    kpis: [],
    funnel: [],
    channels: [],
    speed_to_lead: [],
    lost_reasons: [],
    objections: [],
    heatmap: [],
    coverage: [],
  };
  if (state === "insufficient") {
    // Gold is built but holds almost nothing yet: two leads, no closed journeys, unknown comparisons.
    const rows: FunnelRow[] = STAGES.map((stage, i) => ({
      channel: "all",
      stage_number: i + 1,
      stage,
      reached: i === 0 ? 2 : i === 1 ? 1 : 0,
      rate_of_cohort: i === 0 ? 1 : i === 1 ? 0.5 : 0,
      rate_from_previous: i === 0 ? null : i === 1 ? 0.5 : 0,
    }));
    return {
      ...base,
      kpis: [
        {
          metric: "new_leads",
          unit: "count",
          higher_is_better: true,
          current_value: 2,
          previous_value: null,
        },
        {
          metric: "median_first_response_hours",
          unit: "business_hours",
          higher_is_better: false,
          current_value: null,
          previous_value: null,
        },
        {
          metric: "win_rate",
          unit: "ratio",
          higher_is_better: true,
          current_value: null,
          previous_value: null,
        },
      ],
      funnel: rows,
      speed_to_lead: SPEED.map(([bucket], i) => ({
        bucket_order: i + 1,
        bucket,
        channel: "all",
        journeys: 0,
        won: 0,
        lost: 0,
        win_rate: null,
      })),
      coverage: [
        {
          check_name: "threads_without_ai_insight",
          description: "Lead conversations the AI has not summarised yet",
          affected: 2,
        },
      ],
    };
  }
  const rows = funnel(months);
  return {
    ...base,
    kpis: [
      {
        metric: "new_leads",
        unit: "count",
        higher_is_better: true,
        current_value: 31,
        previous_value: 26,
      },
      {
        metric: "median_first_response_hours",
        unit: "business_hours",
        higher_is_better: false,
        current_value: 1.4,
        previous_value: 6.8,
      },
      {
        metric: "share_within_target",
        unit: "ratio",
        higher_is_better: true,
        current_value: 0.86,
        previous_value: 0.52,
      },
      {
        metric: "demo_booking_rate",
        unit: "ratio",
        higher_is_better: true,
        current_value: 0.61,
        previous_value: 0.48,
      },
      {
        metric: "win_rate",
        unit: "ratio",
        higher_is_better: true,
        current_value: 0.27,
        previous_value: 0.18,
      },
      {
        metric: "revenue_won_php",
        unit: "php_illustrative",
        higher_is_better: true,
        current_value: 1_050_000,
        previous_value: 600_000,
      },
    ],
    funnel: rows,
    channels: channels(rows),
    speed_to_lead: speedToLead(),
    lost_reasons: LOST_PER_MONTH.map(([lost_reason, perMonth]) => ({
      lost_reason,
      journeys: Math.round(perMonth * months),
    })).filter((row) => row.journeys > 0),
    objections: [
      {
        objection: "internet_reliability",
        journeys: 26,
        lost_journeys: 7,
        won_journeys: 6,
        open_journeys: 13,
      },
      { objection: "price", journeys: 22, lost_journeys: 8, won_journeys: 5, open_journeys: 9 },
      {
        objection: "data_migration",
        journeys: 17,
        lost_journeys: 3,
        won_journeys: 6,
        open_journeys: 8,
      },
      {
        objection: "needs_approval",
        journeys: 12,
        lost_journeys: 2,
        won_journeys: 3,
        open_journeys: 7,
      },
      { objection: "timing", journeys: 9, lost_journeys: 3, won_journeys: 1, open_journeys: 5 },
      {
        objection: "missing_feature",
        journeys: 6,
        lost_journeys: 2,
        won_journeys: 1,
        open_journeys: 3,
      },
      { objection: "competitor", journeys: 5, lost_journeys: 3, won_journeys: 0, open_journeys: 2 },
    ],
    heatmap: heatmap(),
    coverage: [
      {
        check_name: "messages_without_event_time",
        description: "Messages with no provider time: counted, but not in response times",
        affected: 0,
      },
      {
        check_name: "legacy_closed_without_outcome",
        description: "Leads closed before outcomes were recorded: neither won nor lost",
        affected: 4,
      },
      {
        check_name: "journeys_without_contact_time",
        description:
          "Leads with no conversation or booking (e.g. imported from the workbook): in no cohort",
        affected: 12,
      },
      {
        check_name: "import_baselines_ignored",
        description: "Statuses read from the legacy workbook: never used to time a stage",
        affected: 37,
      },
      {
        check_name: "threads_without_ai_insight",
        description: "Lead conversations the AI has not summarised yet",
        affected: 3,
      },
      {
        check_name: "lead_threads",
        description: "Lead conversations in total (the base of the AI coverage check)",
        affected: 148,
      },
    ],
  };
}

export function mockResponseTimes(weeks: number, asOf: Date, state: AnalyticsMockState) {
  if (state === "empty") return { publication: mockPublication(asOf, false), items: [] };
  const items = responseWeeks(state === "insufficient" ? 1 : weeks, asOf);
  return { publication: mockPublication(asOf, true), items };
}

/** Leads waiting on SolTech past the target. They point at MOCK_LEADS rows, so each links to a real mock lead. */
export function mockAtRisk(limit: number, asOf: Date, state: AnalyticsMockState) {
  if (state !== "normal")
    return { publication: mockPublication(asOf, state !== "empty"), items: [] };
  const hoursAgo = (hours: number) => new Date(asOf.getTime() - hours * 3_600_000).toISOString();
  const items: AtRiskLead[] = [
    {
      record_type: "inquiry",
      lead_id: "70000000-0000-4000-8000-000000000001",
      display_name: null,
      contact_person: null,
      channel: "email",
      current_stage: "contacted",
      waiting_since: hoursAgo(26),
      waited_business_seconds: 11 * 3600,
      waited_wall_seconds: 26 * 3600,
      target_business_seconds: TARGET_SECONDS,
      illustrative_value_php: 150_000,
    },
    {
      record_type: "clinic",
      lead_id: "10000000-0000-4000-8000-000000000003",
      display_name: "Lakeside Diagnostics",
      contact_person: "Jordan Placeholder",
      channel: "calendly",
      current_stage: "demo_booked",
      waiting_since: hoursAgo(9),
      waited_business_seconds: 6 * 3600 + 20 * 60,
      waited_wall_seconds: 9 * 3600,
      target_business_seconds: TARGET_SECONDS,
      illustrative_value_php: 150_000,
    },
  ];
  return { publication: mockPublication(asOf, true), items: items.slice(0, limit) };
}
