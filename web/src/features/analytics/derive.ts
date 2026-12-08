// Plain-words findings the charts lead with, derived only from what gold returned (no new metrics).
import type { FunnelRow, SpeedToLeadRow } from "@/lib/api/types";

// Below this many leads in the window, rates swing on one lead: the funnel still shows counts but says so.
export const MIN_LEADS_FOR_RATES = 10;

/** The stage-to-stage step after first contact with the lowest share moving on; null when no step has a rate. */
export function biggestLeak(stages: FunnelRow[]) {
  let worst: { from: FunnelRow["stage"]; to: FunnelRow["stage"]; rate: number } | null = null;
  for (let i = 1; i < stages.length; i++) {
    const rate = stages[i].rate_from_previous;
    if (rate == null) continue;
    if (!worst || rate < worst.rate)
      worst = { from: stages[i - 1].stage, to: stages[i].stage, rate };
  }
  return worst;
}

/** "Leads answered within an hour won 3.5× as often as leads that waited over a business day." */
export function speedHeadline(rows: SpeedToLeadRow[]) {
  const fast = rows.find((row) => row.bucket === "under_1h");
  const slow = rows.find((row) => row.bucket === "over_1_business_day");
  if (!fast?.win_rate || !slow?.win_rate || fast.journeys < 5 || slow.journeys < 5) return null;
  const times = fast.win_rate / slow.win_rate;
  if (times < 1.2) return null;
  return `Leads answered within an hour won ${times.toFixed(1)}× as often as leads that waited over a business day.`;
}
