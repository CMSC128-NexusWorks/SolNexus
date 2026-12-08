import type { FunnelRow } from "@/lib/api/types";

import { ChartCard, DataTable } from "./chart-card";
import { biggestLeak, MIN_LEADS_FOR_RATES } from "./derive";
import { formatCount, formatPercent, STAGE_LABELS } from "./format";

/**
 * The conversion funnel (D2 order: Contacted → Demo booked → Demo held → Proposal sent → Won), one bar per stage on
 * one baseline, in one hue (a single series needs no legend). Between stages it says how many moved on, and the
 * "biggest leak" callout names the step that loses the most leads: the number SolTech can act on.
 */
export function FunnelChart({ rows, months }: { rows: FunnelRow[]; months: number }) {
  const stages = rows.filter((row) => row.channel === "all");
  const cohort = stages[0]?.reached ?? 0;
  const leak = biggestLeak(stages);
  return (
    <ChartCard
      title="Conversion funnel"
      description={`Leads first contacted in the last ${months} months that reached each stage or beyond.`}
      table={
        <DataTable
          caption="Conversion funnel"
          columns={["Stage", "Leads", "Of all leads", "Moved on from previous stage"]}
          rows={stages.map((row) => [
            STAGE_LABELS[row.stage],
            formatCount(row.reached),
            formatPercent(row.rate_of_cohort),
            formatPercent(row.rate_from_previous),
          ])}
        />
      }
    >
      {cohort === 0 ? (
        <p role="status" className="text-muted-foreground">
          No leads were first contacted in this period.
        </p>
      ) : (
        <>
          {leak && cohort >= MIN_LEADS_FOR_RATES && (
            <p className="rounded-md bg-muted px-3 py-2 text-sm">
              <strong>Biggest leak:</strong> {STAGE_LABELS[leak.from]} → {STAGE_LABELS[leak.to]}.
              Only {formatPercent(leak.rate)} move on.
            </p>
          )}
          {cohort < MIN_LEADS_FOR_RATES && (
            <p role="status" className="text-sm text-muted-foreground">
              Not enough data yet: only {cohort} lead{cohort === 1 ? "" : "s"} in this period, so
              rates can swing on a single lead.
            </p>
          )}
          <ol className="grid gap-1">
            {stages.map((row, i) => (
              <li key={row.stage} className="grid gap-1">
                {i > 0 && (
                  <span className="pl-36 text-xs text-muted-foreground">
                    ↓ {formatPercent(row.rate_from_previous)} moved on
                  </span>
                )}
                <div
                  tabIndex={0}
                  aria-label={`${STAGE_LABELS[row.stage]}: ${formatCount(row.reached)} leads, ${formatPercent(row.rate_of_cohort)} of all leads`}
                  title={`${STAGE_LABELS[row.stage]}: ${formatCount(row.reached)} leads (${formatPercent(row.rate_of_cohort)} of all leads)`}
                  className="grid grid-cols-[8.5rem_1fr] items-center gap-3 rounded-sm text-sm outline-offset-2 hover:bg-muted/50 focus-visible:outline-2"
                >
                  <span className="text-muted-foreground">{STAGE_LABELS[row.stage]}</span>
                  <span className="flex items-center gap-2">
                    <span
                      aria-hidden
                      className="h-5 rounded-r-[4px]"
                      style={{
                        width: `${Math.max(0.5, (row.reached / cohort) * 85)}%`,
                        background: "var(--viz-series-1)",
                      }}
                    />
                    <span className="font-medium tabular-nums">{formatCount(row.reached)}</span>
                    <span className="text-muted-foreground tabular-nums">
                      {formatPercent(row.rate_of_cohort)}
                    </span>
                  </span>
                </div>
              </li>
            ))}
          </ol>
        </>
      )}
    </ChartCard>
  );
}
