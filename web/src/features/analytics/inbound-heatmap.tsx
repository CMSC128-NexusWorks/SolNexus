import type { HeatmapCell } from "@/lib/api/types";

import { ChartCard, DataTable } from "./chart-card";
import { formatCount, WEEKDAYS } from "./format";

// Five sequential steps of one hue (light -> dark = fewer -> more), plus a neutral for zero. Bins split the range into
// equal fifths of the busiest cell, so the legend can state each step's range in words.
const STEPS = [
  "var(--viz-seq-1)",
  "var(--viz-seq-2)",
  "var(--viz-seq-3)",
  "var(--viz-seq-4)",
  "var(--viz-seq-5)",
];
const HOURS = Array.from({ length: 24 }, (_, hour) => hour);

/**
 * When inquiries arrive: inbound customer messages by Manila weekday and hour, over the last 90 days. A heatmap is
 * the form for magnitude on a grid; every cell has its exact count as its accessible name and tooltip, and the
 * table view lists the busiest hours. It tells SolTech when someone must be watching the inbox.
 */
export function InboundHeatmap({ cells }: { cells: HeatmapCell[] }) {
  const byKey = new Map(cells.map((cell) => [`${cell.isodow}-${cell.hour}`, cell]));
  const max = Math.max(0, ...cells.map((cell) => cell.inbound_messages));
  const step = (count: number) =>
    count === 0 || max === 0
      ? "var(--viz-seq-0)"
      : STEPS[Math.min(4, Math.floor((count / max) * 5))];
  const busiest = [...cells].sort((a, b) => b.inbound_messages - a.inbound_messages).slice(0, 10);
  return (
    <ChartCard
      title="When customers write"
      description="Inbound messages by weekday and hour (Manila time), last 90 days."
      table={
        <DataTable
          caption="Busiest hours for inbound messages"
          columns={["Day", "Hour", "Inbound messages", "First contacts"]}
          rows={busiest.map((cell) => [
            WEEKDAYS[cell.isodow - 1],
            `${String(cell.hour).padStart(2, "0")}:00`,
            formatCount(cell.inbound_messages),
            formatCount(cell.first_contacts),
          ])}
        />
      }
    >
      {max === 0 ? (
        <p role="status" className="text-muted-foreground">
          No inbound messages in the last 90 days.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <div
            role="table"
            aria-label="Inbound messages by weekday and hour"
            className="grid min-w-[560px] grid-cols-[2.5rem_repeat(24,minmax(0,1fr))] gap-[2px] text-[11px]"
          >
            <span />
            {HOURS.map((hour) => (
              <span key={hour} className="text-center text-muted-foreground" aria-hidden>
                {hour % 3 === 0 ? hour : ""}
              </span>
            ))}
            {WEEKDAYS.map((day, index) => (
              <div key={day} role="row" className="contents">
                <span role="rowheader" className="self-center text-muted-foreground">
                  {day}
                </span>
                {HOURS.map((hour) => {
                  const count = byKey.get(`${index + 1}-${hour}`)?.inbound_messages ?? 0;
                  const label = `${day} ${String(hour).padStart(2, "0")}:00: ${formatCount(count)} inbound messages`;
                  return (
                    <span
                      key={hour}
                      role="cell"
                      aria-label={label}
                      title={label}
                      className="h-5 rounded-[2px]"
                      style={{ background: step(count) }}
                    />
                  );
                })}
              </div>
            ))}
          </div>
          <div className="mt-3 flex items-center gap-2 text-xs text-muted-foreground" aria-hidden>
            Fewer
            {STEPS.map((color) => (
              <span key={color} className="h-3 w-6 rounded-[2px]" style={{ background: color }} />
            ))}
            More (busiest hour: {formatCount(max)})
          </div>
        </div>
      )}
    </ChartCard>
  );
}
