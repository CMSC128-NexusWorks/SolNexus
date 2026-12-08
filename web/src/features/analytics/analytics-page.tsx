import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "@/components/ui/empty";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { DataState } from "@/features/leads/data-state";
import { formatDateTime } from "@/lib/format";

import { FunnelChart } from "./funnel-chart";
import { InboundHeatmap } from "./inbound-heatmap";
import { KpiTiles } from "./kpi-tiles";
import { CoverageNote, LeadsAtRisk, LossReasons } from "./loss-and-risk";
import { useAnalyticsOverview, useAtRiskLeads, useResponseTimes } from "./queries";
import { ResponseTrendChart, type TimeMeasure } from "./response-trend-chart";
import { ChannelComparisonCard, SpeedToLeadChart } from "./speed-and-channels";

const PERIODS = [3, 6, 12] as const;
// The response-time trend covers the same span as the period, in whole weeks (the API allows 4–52).
const weeksFor = (months: number) => Math.min(52, Math.max(4, Math.round(months * 4.35)));

/**
 * "How are we doing?" (FR-15, gold-analytics-v1.md): the conversion funnel and reply-speed story for SolTech's owners,
 * read from the published gold layer. Order follows the questions they ask: the headline numbers, where leads drop
 * out, whether speed matters, how fast we are, why we lose, who is waiting right now, and when customers write.
 *
 * Filters sit in one row above everything and scope every section (dataviz). While a new period loads, the previous
 * numbers stay on screen, dimmed, instead of flashing a skeleton.
 */
export function AnalyticsPage() {
  const [months, setMonths] = useState<number>(6);
  const [measure, setMeasure] = useState<TimeMeasure>("business");
  const overview = useAnalyticsOverview(months);
  const responseTimes = useResponseTimes(weeksFor(months));
  const atRisk = useAtRiskLeads();
  const data = overview.data;
  const refreshing = overview.isPlaceholderData || responseTimes.isPlaceholderData;
  const targetSeconds = (data?.settings?.response_target_business_hours ?? 4) * 3600;

  return (
    <div className="grid gap-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="grid gap-1">
          <h1 className="text-3xl font-semibold">How are we doing?</h1>
          <p className="text-muted-foreground">
            Conversion and reply speed, from every email and booking SolNexus has seen.
            {data?.publication.as_of && <> Data as of {formatDateTime(data.publication.as_of)}.</>}
          </p>
        </div>
        {data?.is_demo_data && (
          <Badge variant="outline" className="text-sm">
            Demo data (synthetic)
          </Badge>
        )}
      </header>

      <div className="flex flex-wrap items-center gap-4" aria-label="Filters">
        <div className="flex items-center gap-2 text-sm">
          <span className="text-muted-foreground" id="period-label">
            Period
          </span>
          <ToggleGroup
            type="single"
            variant="outline"
            aria-labelledby="period-label"
            value={String(months)}
            onValueChange={(value) => value && setMonths(Number(value))}
          >
            {PERIODS.map((period) => (
              <ToggleGroupItem key={period} value={String(period)}>
                {period} months
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
        </div>
        <div className="flex items-center gap-2 text-sm">
          <span className="text-muted-foreground" id="measure-label">
            Reply time in
          </span>
          <ToggleGroup
            type="single"
            variant="outline"
            aria-labelledby="measure-label"
            value={measure}
            onValueChange={(value) => value && setMeasure(value as TimeMeasure)}
          >
            <ToggleGroupItem value="business">Business hours</ToggleGroupItem>
            <ToggleGroupItem value="wall">Clock time</ToggleGroupItem>
          </ToggleGroup>
        </div>
      </div>

      {overview.isPending && <p role="status">Loading analytics…</p>}
      <DataState pending={false} error={overview.error} retry={() => void overview.refetch()} />

      {data && !data.publication.published_at && (
        <Empty className="rounded-xl ring-1 ring-foreground/10">
          <EmptyHeader>
            <EmptyTitle>Analytics aren't built yet</EmptyTitle>
            <EmptyDescription>
              They appear a few minutes after the next data refresh, once Airflow has published the
              analytics tables.
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      )}

      {data?.publication.published_at && (
        <div
          className="grid gap-6 transition-opacity"
          style={{ opacity: refreshing ? 0.6 : 1 }}
          aria-busy={refreshing}
        >
          {data.publication.is_stale && (
            <p role="status" className="rounded-md bg-muted px-3 py-2 text-sm">
              These numbers may be out of date: the analytics were last built from data as of{" "}
              {formatDateTime(data.publication.as_of)}.
            </p>
          )}
          <KpiTiles overview={data} />
          <div className="grid gap-6 lg:grid-cols-2">
            <FunnelChart rows={data.funnel} months={months} />
            <SpeedToLeadChart overview={data} />
          </div>
          <div className="grid gap-6 lg:grid-cols-[2fr_1fr]">
            {/* A failed request must not read as "not enough data": say it failed and offer a retry. */}
            {responseTimes.error ? (
              <DataState
                pending={false}
                error={responseTimes.error}
                retry={() => void responseTimes.refetch()}
              />
            ) : (
              <ResponseTrendChart
                weeks={responseTimes.data?.items ?? []}
                measure={measure}
                targetSeconds={targetSeconds}
              />
            )}
            <ChannelComparisonCard channels={data.channels} />
          </div>
          {atRisk.error ? (
            <DataState pending={false} error={atRisk.error} retry={() => void atRisk.refetch()} />
          ) : (
            <LeadsAtRisk items={atRisk.data?.items ?? []} measure={measure} />
          )}
          <LossReasons lostReasons={data.lost_reasons} objections={data.objections} />
          <InboundHeatmap cells={data.heatmap} />
          <CoverageNote checks={data.coverage} />
        </div>
      )}
    </div>
  );
}
