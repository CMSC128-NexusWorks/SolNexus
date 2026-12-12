import type { ReactNode } from "react";
import {
  AlertCircle,
  ArrowRight,
  Calendar,
  Clock,
  Mail,
  Phone,
  User,
  type LucideIcon,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { LeadRow } from "@/lib/api/types";
import { formatDateTime, manilaDate } from "@/lib/format";

import { LEAD_CELL_CLASS, LEAD_COLUMN_WIDTHS } from "./lead-columns";
import { LeadLink } from "./lead-link";

/**
 * Cells and column widths shared by every dashboard lead table (SNX-89, dashboard HCI design "PR 1"). Due today, Needs
 * clinic name, All leads and Suggested follow-ups all render from here, so their columns line up and cannot drift
 * apart again. The tables keep SNX-81's five grouped columns (they fit down to 768px without sideways scrolling); the
 * lines inside a grouped cell are told apart by an icon instead of by splitting them into more columns.
 */

export function LeadTableHeader({ second }: { second: "Status" | "Suggestion" }) {
  const headings = ["Clinic / contact", second, "Next", "Last contact", "Actions"];
  return (
    <TableHeader className="bg-muted">
      <TableRow>
        {headings.map((heading, i) => (
          <TableHead scope="col" key={heading} className={`p-3 ${LEAD_COLUMN_WIDTHS[i]}`}>
            {heading}
          </TableHead>
        ))}
      </TableRow>
    </TableHeader>
  );
}

/**
 * One labelled line in a grouped cell: a muted icon in a fixed-width gutter, so the text of every line starts at the
 * same place and wrapped text stays under its own line. A missing value still gets its line, as muted italic text
 * ("No email"), so every row keeps the same shape and gaps stand out to staff cleaning up lead data.
 */
export function IconLine({
  icon: Icon,
  children,
  missing,
  className,
}: {
  icon: LucideIcon;
  children?: ReactNode;
  missing: string;
  className?: string;
}) {
  const empty = children === null || children === undefined || children === "";
  return (
    // min-w-0 and wrap-anywhere let a long unbroken value (an email, a phone without spaces) wrap inside a narrow
    // column: break-words alone does not lower a flex or grid item's minimum width, so the value would overflow the
    // cell at tablet width (768px).
    <div data-line className={`flex min-w-0 items-start gap-1.5 ${className ?? ""}`}>
      <Icon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
      <span className="min-w-0 wrap-anywhere">
        {empty ? <span className="text-muted-foreground italic">{missing}</span> : children}
      </span>
    </div>
  );
}

/** The clinic name is the row's title, so it alone has no icon; the contact lines follow in a fixed order. */
export function ClinicContactCell({ row }: { row: LeadRow }) {
  return (
    <TableCell className={LEAD_CELL_CLASS}>
      <LeadLink className="font-medium underline underline-offset-4" leadId={row.lead_id}>
        {row.clinic_name ?? row.proposed_clinic_name ?? "Clinic name unknown"}
      </LeadLink>
      {!row.clinic_name && row.proposed_clinic_name && (
        <div>
          {/* Wraps in a narrow column instead of overlapping the next one (SNX-45). */}
          <Badge variant="outline" className="h-auto whitespace-normal">
            Proposed · from booking form
          </Badge>
          <div className="text-muted-foreground">Clinic name not confirmed yet</div>
        </div>
      )}
      <div className="mt-1 grid gap-0.5">
        <IconLine icon={User} missing="No contact person">
          {row.contact_person}
        </IconLine>
        <IconLine icon={Phone} missing="No phone">
          {row.contact_number}
        </IconLine>
        <IconLine icon={Mail} missing="No email">
          {row.email}
        </IconLine>
      </div>
      {row.pending_projection && <small>Staff changes pending sync</small>}
    </TableCell>
  );
}

/**
 * What happens next: the follow-up date (with the Overdue marker beside it, where the lateness is), the next step,
 * then the next booked meeting. A closed lead is never overdue, even if an old date remains on the record.
 */
export function NextCell({ row }: { row: LeadRow }) {
  const overdue =
    row.status_code !== "closed" &&
    !!row.next_action_date &&
    row.next_action_date < manilaDate(new Date());
  return (
    <TableCell className={LEAD_CELL_CLASS}>
      <div className="grid gap-0.5">
        <IconLine icon={Calendar} missing="Not scheduled">
          {row.next_action_date && (
            <>
              <span className="font-mono text-xs">Follow up on {row.next_action_date}</span>
              {overdue && (
                <span className="ml-2 inline-flex items-center gap-1 text-destructive">
                  <AlertCircle aria-hidden="true" className="size-3.5" />
                  Overdue
                </span>
              )}
            </>
          )}
        </IconLine>
        <IconLine icon={ArrowRight} missing="No next step">
          {row.next_step}
        </IconLine>
        <IconLine icon={Clock} missing="No meeting booked">
          {row.next_meeting_at && formatDateTime(row.next_meeting_at)}
        </IconLine>
      </div>
    </TableCell>
  );
}

/** When the lead was last in touch, and over which channel. Derived and read-only. */
export function LastContactCell({ row }: { row: LeadRow }) {
  return (
    <TableCell className={LEAD_CELL_CLASS}>
      {row.last_contact_at
        ? new Date(row.last_contact_at).toLocaleString("en-PH", { timeZone: "Asia/Manila" })
        : "No dated contact"}
      <div className="mt-1 text-muted-foreground">
        {row.channels?.length
          ? row.channels.map((channel) => (
              <span key={channel} className="mr-2 inline-flex items-center gap-1">
                <Mail aria-hidden="true" className="size-3.5" />
                {channel}
              </span>
            ))
          : "No channel recorded"}
      </div>
    </TableCell>
  );
}
