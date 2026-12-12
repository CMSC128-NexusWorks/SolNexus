import { Bell, CalendarClock, Check, FileText, Phone, X, type LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { LeadRow } from "@/lib/api/types";
import { cn } from "@/lib/utils";

import { statusLabel } from "./status-label";

type PillKind =
  | "contacted"
  | "proposal_sent"
  | "awaiting_demo"
  | "follow_up_needed"
  | "closed-won"
  | "closed-lost"
  | "closed"
  | "unknown";

/**
 * Colour and icon per status (SNX-88, dashboard HCI design). Light shades with dark text keep every pill above WCAG AA
 * contrast; the app has no dark-mode toggle, so these are tuned for the light theme only. A lost lead and a legacy
 * closed lead (no outcome) share the neutral grey: both are finished work that needs no attention.
 */
const PILLS: Record<PillKind, { className: string; icon?: LucideIcon }> = {
  contacted: { className: "border-blue-200 bg-blue-50 text-blue-800", icon: Phone },
  proposal_sent: { className: "border-violet-200 bg-violet-50 text-violet-800", icon: FileText },
  awaiting_demo: { className: "border-amber-200 bg-amber-50 text-amber-900", icon: CalendarClock },
  follow_up_needed: { className: "border-orange-200 bg-orange-50 text-orange-900", icon: Bell },
  "closed-won": { className: "border-green-200 bg-green-50 text-green-800", icon: Check },
  "closed-lost": { className: "border-border bg-muted text-muted-foreground", icon: X },
  closed: { className: "border-border bg-muted text-muted-foreground", icon: X },
  // Unknown is the absence of a status, so it gets an empty-looking dashed outline and no icon.
  unknown: {
    className: "border-dashed border-muted-foreground/50 bg-transparent text-muted-foreground",
  },
};

function pillKind(row: LeadRow): PillKind {
  if (!row.status_code) return "unknown";
  if (row.status_code !== "closed") return row.status_code;
  return row.close_outcome ? `closed-${row.close_outcome}` : "closed";
}

/**
 * A lead's status as a coloured pill. The words come from `statusLabel`, so a closed lead still reads
 * "Closed · Lost (reason)" and colour is never the only signal.
 */
export function StatusPill({ row }: { row: LeadRow }) {
  const kind = pillKind(row);
  const { className, icon: Icon } = PILLS[kind];
  return (
    <Badge
      variant="outline"
      data-status={kind}
      // Wraps inside a narrow table column (768px, SNX-45) instead of spilling into the next one.
      className={cn("h-auto whitespace-normal", className)}
    >
      {Icon && <Icon aria-hidden="true" />}
      {statusLabel(row)}
    </Badge>
  );
}
