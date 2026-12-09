import { Fragment, useState } from "react";
import { Link, useLocation } from "react-router";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatDateTime, manilaDate } from "@/lib/format";
import { type LeadRow } from "@/lib/api/types";
import { SUGGESTED_ACTIONS } from "./follow-up";
import {
  Table,
  TableHeader,
  TableBody,
  TableRow,
  TableHead,
  TableCell,
} from "@/components/ui/table";
import { RowEditor } from "./row-editor";
import { UrgencyBadge } from "./insight";
import { AlertCircle, Mail, Pencil, RotateCcw } from "lucide-react";
import { ReopenLead } from "./reopen-lead";
import { statusLabel } from "./status-label";

/**
 * Links and buttons stay separate so keyboard navigation and editing never trigger each other.
 *
 * A booking inquiry (SNX-75) shows the clinic name its booking form proposed, labelled as a proposal, with a Confirm
 * action instead of "Email to ask"; its clinic name stays unknown until staff confirm it.
 *
 * A closed lead (SNX-83) says how it ended and offers Reopen. A closed inquiry is read-only until reopened, so it
 * offers nothing else; a closed clinic keeps Edit row, where staff may correct its outcome without reopening.
 */
export function LeadTable({ rows, empty }: { rows: LeadRow[]; empty: string }) {
  const [editing, setEditing] = useState<string | null>(null);
  const [reopening, setReopening] = useState<string | null>(null);
  const location = useLocation();
  if (!rows.length)
    return (
      <p role="status" className="rounded border p-5 text-muted-foreground">
        {empty}
      </p>
    );
  return (
    <div className="overflow-x-auto rounded-md border">
      {/* Fixed table layout lets long notes wrap inside five meaningful columns instead of forcing page-level scrolling. */}
      <Table className="w-full table-fixed text-left text-sm">
        <TableHeader className="bg-muted">
          <TableRow>
            {[
              ["Clinic / contact", "w-[23%]"],
              ["Status", "w-[18%]"],
              ["Next", "w-[26%]"],
              ["Last contact", "w-[18%]"],
              ["Actions", "w-[15%]"],
            ].map(([h, width]) => (
              <TableHead scope="col" key={h} className={`p-3 ${width}`}>
                {h}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <Fragment key={row.lead_id}>
              <TableRow className="border-t align-top">
                <TableCell className="p-3 break-words whitespace-normal">
                  <Link
                    className="font-medium underline underline-offset-4"
                    to={`/leads/${row.lead_id}`}
                    state={{ returnTo: location.pathname + location.search }}
                  >
                    {row.clinic_name ?? row.proposed_clinic_name ?? "Clinic name unknown"}
                  </Link>
                  {!row.clinic_name && row.proposed_clinic_name && (
                    <div>
                      {/* Wraps in a narrow column instead of overlapping the next one (SNX-45). */}
                      <Badge variant="outline" className="h-auto whitespace-normal">
                        Proposed · from booking form
                      </Badge>
                      <div className="text-muted-foreground">Clinic name not confirmed yet</div>
                    </div>
                  )}
                  <div>{row.contact_person}</div>
                  <div>{row.contact_number ?? "Phone unknown"}</div>
                  {row.email && <div>{row.email}</div>}
                  {row.pending_projection && <small>Staff changes pending sync</small>}
                </TableCell>
                <TableCell className="p-3 break-words whitespace-normal">
                  {statusLabel(row)}
                  {row.latest_topic && (
                    <div className="mt-1 text-muted-foreground" aria-label="Suggested topic">
                      {row.latest_topic}
                    </div>
                  )}
                  {row.suggested_action && (
                    <div className="text-muted-foreground">
                      Suggested: {SUGGESTED_ACTIONS[row.suggested_action].label}
                    </div>
                  )}
                  <UrgencyBadge insight={row.insight} />
                </TableCell>
                <TableCell className="p-3 break-words whitespace-normal">
                  <div>{row.next_step ?? "No next step"}</div>
                  <div className="mt-1 font-mono text-xs">
                    Follow up on: {row.next_action_date ?? "Not scheduled"}
                  </div>
                  <div className="mt-1 text-muted-foreground">
                    {row.next_meeting_at
                      ? formatDateTime(row.next_meeting_at)
                      : "No meeting booked"}
                  </div>
                </TableCell>
                <TableCell className="p-3 break-words whitespace-normal">
                  {row.last_contact_at
                    ? new Date(row.last_contact_at).toLocaleString("en-PH", {
                        timeZone: "Asia/Manila",
                      })
                    : "No dated contact"}
                  <div className="mt-1 text-muted-foreground">
                    {row.channels?.length
                      ? row.channels.map((channel) => {
                          return (
                            <span key={channel} className="mr-2 inline-flex items-center gap-1">
                              <Mail aria-hidden="true" className="size-3.5" />
                              {channel}
                            </span>
                          );
                        })
                      : "No channel recorded"}
                    {row.status_code !== "closed" &&
                      row.next_action_date &&
                      row.next_action_date < manilaDate(new Date()) && (
                        <span className="mt-1 flex items-center gap-1 text-destructive">
                          <AlertCircle aria-hidden="true" className="size-3.5" />
                          Overdue
                        </span>
                      )}
                  </div>
                </TableCell>
                <TableCell className="p-3 break-words whitespace-normal">
                  {!closedInquiry(row) && (
                    <Button variant="outline" size="sm" onClick={() => setEditing(row.lead_id)}>
                      <Pencil aria-hidden="true" />
                      Edit row
                    </Button>
                  )}
                  {row.status_code === "closed" && (
                    <div className={closedInquiry(row) ? undefined : "mt-2"}>
                      <Button variant="outline" size="sm" onClick={() => setReopening(row.lead_id)}>
                        <RotateCcw aria-hidden="true" />
                        Reopen
                      </Button>
                    </div>
                  )}
                  {row.record_type === "inquiry" && row.next_action === "confirm_proposed_name" && (
                    <div className="mt-2">
                      <Link
                        className="underline"
                        to={`/leads/${row.lead_id}`}
                        state={{ returnTo: location.pathname + location.search }}
                      >
                        Confirm proposed name
                      </Link>
                    </div>
                  )}
                  {row.record_type === "inquiry" &&
                    !closedInquiry(row) &&
                    row.next_action !== "confirm_proposed_name" && (
                      <div className="mt-2">
                        {row.email ? (
                          <a
                            className="underline"
                            href={`mailto:${encodeURIComponent(row.email)}?subject=Your%20clinic%20name&body=Could%20you%20please%20confirm%20your%20clinic%20name%3F`}
                          >
                            Email to ask
                          </a>
                        ) : (
                          <span>Add an email to ask</span>
                        )}
                        <br />
                        <Link
                          className="underline"
                          to={`/leads/${row.lead_id}`}
                          state={{ returnTo: location.pathname + location.search }}
                        >
                          Review reply and confirm
                        </Link>
                      </div>
                    )}
                </TableCell>
              </TableRow>
              {editing === row.lead_id && (
                <TableRow>
                  <TableCell colSpan={5}>
                    <RowEditor row={row} close={() => setEditing(null)} />
                  </TableCell>
                </TableRow>
              )}
              {reopening === row.lead_id && (
                <TableRow>
                  <TableCell colSpan={5}>
                    <ReopenLead
                      row={row}
                      name={row.clinic_name ?? "Clinic name unknown"}
                      close={() => setReopening(null)}
                    />
                  </TableCell>
                </TableRow>
              )}
            </Fragment>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

/** An inquiry closed as lost: listed, but read-only until it is reopened (the API answers 409 inquiry_closed). */
function closedInquiry(row: LeadRow) {
  return row.record_type === "inquiry" && row.status_code === "closed";
}
