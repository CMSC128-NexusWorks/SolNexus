import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react";

import type { AnalyticsOverview, Kpi } from "@/lib/api/types";

import { formatKpiDelta, formatKpiValue, KPI_LABELS } from "./format";

/**
 * The KPI row: one stat tile per headline number (dataviz: a single value is a stat tile, not a chart).
 * Each delta says its direction three ways (arrow, sign and the words "better"/"worse"), so colour is never the only
 * cue; green and red follow whether the change is good for SolTech, not whether the number went up.
 */
export function KpiTiles({ overview }: { overview: AnalyticsOverview }) {
  const days = overview.settings?.kpi_period_days ?? 30;
  const targetHours = overview.settings?.response_target_business_hours ?? 4;
  return (
    <section aria-labelledby="kpi-heading" className="grid gap-3">
      <h2 id="kpi-heading" className="sr-only">
        Key numbers, last {days} days
      </h2>
      <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
        {overview.kpis.map((kpi) => (
          <KpiTile key={kpi.metric} kpi={kpi} days={days} targetHours={targetHours} />
        ))}
      </ul>
    </section>
  );
}

function KpiTile({ kpi, days, targetHours }: { kpi: Kpi; days: number; targetHours: number }) {
  const { label, help } = KPI_LABELS[kpi.metric];
  const delta = formatKpiDelta(kpi);
  const change =
    kpi.current_value == null || kpi.previous_value == null
      ? 0
      : kpi.current_value - kpi.previous_value;
  const better = change !== 0 && change > 0 === kpi.higher_is_better;
  const Arrow = change > 0 ? ArrowUpRight : change < 0 ? ArrowDownRight : Minus;
  const helpText =
    kpi.metric === "share_within_target"
      ? `Customer messages answered within ${targetHours} business hours`
      : help;
  return (
    <li className="grid content-start gap-1 rounded-xl p-4 ring-1 ring-foreground/10">
      <span className="text-sm text-muted-foreground" title={helpText}>
        {label}
      </span>
      <span className="text-3xl font-semibold">{formatKpiValue(kpi, kpi.current_value)}</span>
      {delta ? (
        <span
          // Inline flow, not flex: as flex items the delta and "vs previous" shrink into two cramped columns.
          className="block text-sm"
          style={{
            color:
              change === 0 ? undefined : better ? "var(--viz-good-text)" : "var(--viz-bad-text)",
          }}
        >
          <Arrow aria-hidden className="mr-0.5 inline size-4 align-[-3px]" />
          {delta} {change === 0 ? "" : better ? "better" : "worse"}
          <span className="text-muted-foreground"> vs previous {days} days</span>
        </span>
      ) : (
        <span className="text-sm text-muted-foreground">
          {kpi.current_value == null ? "Not enough data yet" : "No earlier period to compare"}
        </span>
      )}
    </li>
  );
}
