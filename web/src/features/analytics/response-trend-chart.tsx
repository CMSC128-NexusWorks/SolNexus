import { useState, type KeyboardEvent, type PointerEvent } from "react";

import type { ResponseTimeWeek } from "@/lib/api/types";

import { ChartCard, DataTable } from "./chart-card";
import { formatCount, formatDuration, formatPercent, formatShortWeek } from "./format";

export type TimeMeasure = "business" | "wall";

// The SVG's own coordinate space; it scales to the card's width with its aspect ratio kept.
const WIDTH = 720;
const HEIGHT = 240;
const PAD = { top: 16, right: 16, bottom: 28, left: 44 };

/**
 * Weekly median reply time for all channels, against the business-hours target. One series, so no legend: the title
 * names it. A vertical crosshair snaps to the nearest week on hover or arrow keys, and its readout lists that week's
 * median, p90, share within target and unanswered count. The 2px line, 8px end-dot and hairline solid grid follow
 * the dataviz mark specs; only the target line is dashed, because it is a threshold, not data.
 */
export function ResponseTrendChart({
  weeks,
  measure,
  targetSeconds,
}: {
  weeks: ResponseTimeWeek[];
  measure: TimeMeasure;
  targetSeconds: number;
}) {
  const rows = weeks.filter((row) => row.channel === "all");
  const [active, setActive] = useState<number | null>(null);
  const median = (row: ResponseTimeWeek) =>
    measure === "business" ? row.median_business_seconds : row.median_wall_seconds;
  const p90 = (row: ResponseTimeWeek) =>
    measure === "business" ? row.p90_business_seconds : row.p90_wall_seconds;
  const values = rows.map(median);
  const known = values.filter((value): value is number => value != null);
  // The target only belongs on the business-hours scale: it is defined in business hours.
  const showTarget = measure === "business";
  const top = niceCeiling(Math.max(showTarget ? targetSeconds : 0, ...known, 3600) * 1.1);
  const x = (i: number) =>
    PAD.left + (rows.length <= 1 ? 0 : (i / (rows.length - 1)) * (WIDTH - PAD.left - PAD.right));
  const y = (seconds: number) => PAD.top + (1 - seconds / top) * (HEIGHT - PAD.top - PAD.bottom);
  const path = rows
    .map((row, i) => {
      const value = median(row);
      return value == null ? null : `${x(i)},${y(value)}`;
    })
    .filter(Boolean)
    .join(" L ");
  const ticks = [0, top / 4, top / 2, (3 * top) / 4, top];
  const last = rows.length - 1;
  const shown = active ?? last;

  function nearest(event: PointerEvent<SVGSVGElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    const svgX = ((event.clientX - box.left) / box.width) * WIDTH;
    const step = rows.length <= 1 ? 1 : (WIDTH - PAD.left - PAD.right) / (rows.length - 1);
    setActive(Math.min(last, Math.max(0, Math.round((svgX - PAD.left) / step))));
  }
  function keys(event: KeyboardEvent<SVGSVGElement>) {
    if (event.key === "ArrowLeft") setActive(Math.max(0, shown - 1));
    else if (event.key === "ArrowRight") setActive(Math.min(last, shown + 1));
    else return;
    event.preventDefault();
  }

  const label = measure === "business" ? "business hours" : "clock time";
  return (
    <ChartCard
      title="How fast SolTech replies"
      description={`Median time to answer a customer, per week, in ${label}.${showTarget ? ` Target: ${formatDuration(targetSeconds)}.` : ""}`}
      table={
        <DataTable
          caption="Weekly reply times"
          columns={["Week of", "Median", "90% answered within", "Within target", "Unanswered"]}
          rows={rows.map((row) => [
            formatShortWeek(row.week_start),
            formatDuration(median(row)),
            formatDuration(p90(row)),
            formatPercent(row.share_within_target),
            formatCount(row.unanswered),
          ])}
        />
      }
    >
      {known.length === 0 ? (
        <p role="status" className="text-muted-foreground">
          Not enough data yet: no customer message has been answered in this period.
        </p>
      ) : (
        <div className="relative">
          <svg
            viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
            className="w-full touch-none outline-offset-2 focus-visible:outline-2"
            role="img"
            tabIndex={0}
            aria-label={`Median reply time per week. Latest week: ${formatDuration(values[last])}. Use the left and right arrow keys to read each week.`}
            onPointerMove={nearest}
            onPointerLeave={() => setActive(null)}
            onKeyDown={keys}
            onBlur={() => setActive(null)}
          >
            {ticks.map((tick) => (
              <g key={tick}>
                <line
                  x1={PAD.left}
                  x2={WIDTH - PAD.right}
                  y1={y(tick)}
                  y2={y(tick)}
                  stroke={tick === 0 ? "var(--viz-axis)" : "var(--viz-grid)"}
                  strokeWidth={1}
                />
                <text
                  x={PAD.left - 6}
                  y={y(tick) + 4}
                  textAnchor="end"
                  className="fill-muted-foreground text-[11px] tabular-nums"
                >
                  {Math.round(tick / 3600)}h
                </text>
              </g>
            ))}
            {[0, Math.floor(last / 2), last].map((i) => (
              <text
                key={i}
                x={x(i)}
                y={HEIGHT - 8}
                textAnchor={i === 0 ? "start" : i === last ? "end" : "middle"}
                className="fill-muted-foreground text-[11px]"
              >
                {formatShortWeek(rows[i].week_start)}
              </text>
            ))}
            {showTarget && (
              <g>
                <line
                  x1={PAD.left}
                  x2={WIDTH - PAD.right}
                  y1={y(targetSeconds)}
                  y2={y(targetSeconds)}
                  stroke="currentColor"
                  className="text-muted-foreground"
                  strokeDasharray="4 4"
                  strokeWidth={1}
                />
                <text
                  x={WIDTH - PAD.right}
                  y={y(targetSeconds) - 6}
                  textAnchor="end"
                  className="fill-muted-foreground text-[11px]"
                >
                  {formatDuration(targetSeconds)} target
                </text>
              </g>
            )}
            <path
              d={`M ${path}`}
              fill="none"
              stroke="var(--viz-series-1)"
              strokeWidth={2}
              strokeLinejoin="round"
              strokeLinecap="round"
            />
            {values[last] != null && (
              <circle
                cx={x(last)}
                cy={y(values[last]!)}
                r={4}
                fill="var(--viz-series-1)"
                stroke="var(--background)"
                strokeWidth={2}
              />
            )}
            {active != null && (
              <line
                x1={x(active)}
                x2={x(active)}
                y1={PAD.top}
                y2={HEIGHT - PAD.bottom}
                stroke="var(--viz-axis)"
                strokeWidth={1}
              />
            )}
          </svg>
          {active != null && rows[active] && (
            <div
              role="status"
              className="pointer-events-none absolute top-2 rounded-md border bg-popover px-3 py-2 text-xs shadow-sm"
              style={
                x(active) > WIDTH / 2
                  ? { right: `${(1 - x(active) / WIDTH) * 100 + 2}%` }
                  : { left: `${(x(active) / WIDTH) * 100 + 2}%` }
              }
            >
              <div className="text-muted-foreground">
                Week of {formatShortWeek(rows[active].week_start)}
              </div>
              <div className="text-sm font-semibold">
                {formatDuration(median(rows[active]))} median
              </div>
              <div>90% within {formatDuration(p90(rows[active]))}</div>
              <div>{formatPercent(rows[active].share_within_target)} within target</div>
              <div>{formatCount(rows[active].unanswered)} unanswered</div>
            </div>
          )}
        </div>
      )}
    </ChartCard>
  );
}

/** A round axis top in whole hours: 1, 2, 4, 8, 12, 16, 24, then multiples of 24. */
function niceCeiling(seconds: number) {
  const hours = seconds / 3600;
  const steps = [1, 2, 4, 8, 12, 16, 24];
  const step = steps.find((h) => h >= hours) ?? Math.ceil(hours / 24) * 24;
  return step * 3600;
}
