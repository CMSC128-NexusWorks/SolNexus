import type { AnalyticsOverview, ChannelComparison } from "@/lib/api/types";

import { BarList, ChartCard, DataTable } from "./chart-card";
import { speedHeadline } from "./derive";
import { BUCKET_LABELS, CHANNEL_LABELS, formatCount, formatPercent } from "./format";

/**
 * "Speed wins deals": the win rate of finished leads by how fast SolTech first replied. The headline compares the
 * fastest bucket with the slowest answered one in plain words, because that ratio is the business case for replying
 * quickly. Only mature journeys count (closed, or contacted at least the maturity period ago), so recent leads that
 * simply haven't decided yet don't drag the fast buckets down.
 */
export function SpeedToLeadChart({ overview }: { overview: AnalyticsOverview }) {
  const rows = overview.speed_to_lead.filter((row) => row.channel === "all");
  const headline = speedHeadline(rows);
  const maturity = overview.settings?.speed_to_lead_maturity_days ?? 30;
  return (
    <ChartCard
      title="Speed wins deals"
      description={
        headline ??
        `Win rate by how fast SolTech first replied. Leads count once closed or ${maturity} days old.`
      }
      table={
        <DataTable
          caption="Win rate by first reply time"
          columns={["First reply", "Leads", "Won", "Lost", "Win rate"]}
          rows={rows.map((row) => [
            BUCKET_LABELS[row.bucket],
            formatCount(row.journeys),
            formatCount(row.won),
            formatCount(row.lost),
            formatPercent(row.win_rate),
          ])}
        />
      }
    >
      {rows.every((row) => row.journeys === 0) ? (
        <p role="status" className="text-muted-foreground">
          Not enough data yet: no lead has been open {maturity} days or closed.
        </p>
      ) : (
        <BarList
          max={1}
          rows={rows.map((row) => ({
            key: row.bucket,
            label: (
              <>
                {BUCKET_LABELS[row.bucket]}{" "}
                <span className="text-xs">· {formatCount(row.journeys)} leads</span>
              </>
            ),
            value: row.win_rate,
            display: row.win_rate == null ? "—" : `${formatPercent(row.win_rate)} won`,
            detail: `First reply ${BUCKET_LABELS[row.bucket].toLowerCase()}: ${formatCount(row.won)} of ${formatCount(row.journeys)} leads won (${formatPercent(row.win_rate)})`,
          }))}
        />
      )}
    </ChartCard>
  );
}

/**
 * Demo booking vs email inquiry: per first-touch channel, the share that booked a demo and the share that won,
 * as meters (a ratio against a whole per named row; the track is a light step of the fill's own hue).
 */
export function ChannelComparisonCard({ channels }: { channels: ChannelComparison[] }) {
  const shown = channels.filter((row) => row.leads > 0);
  return (
    <ChartCard
      title="Demo booking vs email inquiry"
      description="How leads from each first contact went on, over the same period."
      table={
        <DataTable
          caption="Conversion by first-contact channel"
          columns={["Channel", "Leads", "Booked a demo", "Won"]}
          rows={shown.map((row) => [
            CHANNEL_LABELS[row.channel],
            formatCount(row.leads),
            `${formatCount(row.demo_booked)} (${formatPercent(row.demo_booking_rate)})`,
            `${formatCount(row.won)} (${formatPercent(row.win_rate)})`,
          ])}
        />
      }
    >
      {shown.length === 0 ? (
        <p role="status" className="text-muted-foreground">
          No leads in this period.
        </p>
      ) : (
        <ul className="grid gap-4">
          {shown.map((row) => (
            <li key={row.channel} className="grid gap-1 text-sm">
              <span className="font-medium">
                {CHANNEL_LABELS[row.channel]}{" "}
                <span className="font-normal text-muted-foreground">
                  · {formatCount(row.leads)} leads
                </span>
              </span>
              <Meter label="Booked a demo" value={row.demo_booking_rate} />
              <Meter label="Won" value={row.win_rate} />
            </li>
          ))}
        </ul>
      )}
    </ChartCard>
  );
}

function Meter({ label, value }: { label: string; value: number | null }) {
  return (
    <span
      className="grid grid-cols-[7rem_1fr_3rem] items-center gap-2"
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={value == null ? undefined : Math.round(value * 100)}
      aria-valuetext={formatPercent(value)}
    >
      <span className="text-muted-foreground">{label}</span>
      <span aria-hidden className="h-2 rounded-full" style={{ background: "var(--viz-track)" }}>
        <span
          className="block h-2 rounded-full"
          style={{ width: `${(value ?? 0) * 100}%`, background: "var(--viz-series-1)" }}
        />
      </span>
      <span className="text-right tabular-nums">{formatPercent(value)}</span>
    </span>
  );
}
