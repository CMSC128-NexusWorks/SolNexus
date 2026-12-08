import type { ReactNode } from "react";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

/**
 * The frame every analytics chart sits in: a title that says what is plotted, a one-line takeaway, the chart, and a
 * "Show as table" twin. The table is the accessible equivalent (dataviz rule: tooltips enhance, never gate), so every
 * value on a chart can also be read without a pointer or colour.
 */
export function ChartCard({
  title,
  description,
  children,
  table,
  className,
}: {
  title: string;
  description?: ReactNode;
  children: ReactNode;
  table?: ReactNode;
  className?: string;
}) {
  return (
    <Card className={className}>
      <CardHeader>
        <CardTitle>
          <h2 className="text-base font-semibold">{title}</h2>
        </CardTitle>
        {description && <CardDescription>{description}</CardDescription>}
      </CardHeader>
      <CardContent className="grid gap-4">
        {children}
        {table && (
          <details className="text-sm">
            <summary className="cursor-pointer text-muted-foreground">Show as table</summary>
            <div className="mt-2 overflow-x-auto">{table}</div>
          </details>
        )}
      </CardContent>
    </Card>
  );
}

/** A plain, accessible table for a chart's "Show as table" twin. Numbers align in tabular figures. */
export function DataTable({
  caption,
  columns,
  rows,
}: {
  caption: string;
  columns: string[];
  rows: (string | number)[][];
}) {
  return (
    <table className="w-full text-left tabular-nums">
      <caption className="sr-only">{caption}</caption>
      <thead>
        <tr className="border-b">
          {columns.map((column) => (
            <th key={column} scope="col" className="py-1 pr-4 font-medium">
              {column}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, i) => (
          <tr key={i} className="border-b last:border-0">
            {row.map((cell, j) => (
              <td key={j} className="py-1 pr-4">
                {cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/**
 * One horizontal bar per named row, on one shared baseline (dataviz: ranked bars beat a pie for comparing parts).
 * Thin 16px bars with a 4px rounded data end, the value at the tip in text ink, the name in the row label. Each row is
 * focusable and carries its full reading in its accessible name and tooltip.
 */
export function BarList({
  rows,
  max,
  color = "var(--viz-series-1)",
}: {
  rows: { key: string; label: ReactNode; value: number | null; display: string; detail: string }[];
  max?: number;
  color?: string;
}) {
  const top = max ?? Math.max(1, ...rows.map((row) => row.value ?? 0));
  return (
    <ul className="grid gap-2">
      {rows.map((row) => (
        <li
          key={row.key}
          tabIndex={0}
          title={row.detail}
          aria-label={row.detail}
          className="grid grid-cols-[minmax(8rem,14rem)_1fr] items-center gap-3 rounded-sm text-sm outline-offset-2 hover:bg-muted/50 focus-visible:outline-2"
        >
          <span className="text-muted-foreground">{row.label}</span>
          <span className="flex items-center gap-2">
            <span
              aria-hidden
              className="h-4 rounded-r-[4px]"
              style={{
                width: row.value ? `${Math.max(1, (row.value / top) * 85)}%` : "0",
                background: color,
              }}
            />
            <span className="font-medium tabular-nums">{row.display}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}
