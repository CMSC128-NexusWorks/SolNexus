import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { getAnalyticsOverview, getAtRiskLeads, getResponseTimes } from "@/lib/api/analytics";

// Gold changes only when transform_silver_to_gold publishes (after each silver publication), so a minute of
// staleness costs nothing and saves a refetch on every tab switch.
const GOLD_STALE_MS = 60_000;

export const analyticsKeys = {
  all: ["analytics"] as const,
  overview: (months: number) => ["analytics", "overview", months] as const,
  responseTimes: (weeks: number) => ["analytics", "response-times", weeks] as const,
  atRisk: (limit: number) => ["analytics", "at-risk", limit] as const,
};

/** The overview for the chosen window. The previous window's data stays on screen while the next one loads. */
export function useAnalyticsOverview(months: number) {
  return useQuery({
    queryKey: analyticsKeys.overview(months),
    queryFn: () => getAnalyticsOverview(months),
    staleTime: GOLD_STALE_MS,
    placeholderData: keepPreviousData,
  });
}

export function useResponseTimes(weeks: number) {
  return useQuery({
    queryKey: analyticsKeys.responseTimes(weeks),
    queryFn: () => getResponseTimes(weeks),
    staleTime: GOLD_STALE_MS,
    placeholderData: keepPreviousData,
  });
}

export function useAtRiskLeads(limit = 20) {
  return useQuery({
    queryKey: analyticsKeys.atRisk(limit),
    queryFn: () => getAtRiskLeads(limit),
    staleTime: GOLD_STALE_MS,
  });
}
