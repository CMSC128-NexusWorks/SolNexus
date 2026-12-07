import { apiFetch } from "./client";
import type { AnalyticsOverview, AtRiskPage, ResponseTimesPage } from "./types";

// Gold analytics (FR-15, docs/contracts/gold-analytics-v1.md "API"). Read-only; the server enforces the ranges.

/** KPIs, funnel, channels, speed-to-lead, lost reasons, objections, heatmap and coverage over `months` (1–12). */
export const getAnalyticsOverview = (months: number) =>
  apiFetch<AnalyticsOverview>("/analytics/overview", { query: { months } });

/** Weekly reply times over the last `weeks` (4–52), oldest first. */
export const getResponseTimes = (weeks: number) =>
  apiFetch<ResponseTimesPage>("/analytics/response-times", { query: { weeks } });

/** Open leads waiting on SolTech past the reply target, longest wait first. */
export const getAtRiskLeads = (limit = 20) =>
  apiFetch<AtRiskPage>("/analytics/at-risk", { query: { limit } });
