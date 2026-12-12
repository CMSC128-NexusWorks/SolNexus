import { Fragment, useState } from "react";
import { Button } from "@/components/ui/button";
import { type LeadRow } from "@/lib/api/types";
import { SUGGESTED_ACTIONS } from "./follow-up";
import { Table, TableBody, TableRow, TableCell } from "@/components/ui/table";
import { ClinicContactCell, LastContactCell, LeadTableHeader, NextCell } from "./lead-cells";
import { LEAD_CELL_CLASS } from "./lead-columns";
import { RowEditor } from "./row-editor";
import { UrgencyBadge } from "./insight";
import { Pencil, RotateCcw } from "lucide-react";
import { ReopenLead } from "./reopen-lead";
import { LeadLink } from "./lead-link";
import { StatusPill } from "./status-pill";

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
  if (!rows.length)
    return (
      <p role="status" className="rounded border p-5 text-muted-foreground">
        {empty}
      </p>
    );
  return (
    <div className="overflow-x-auto rounded-md border">
      {/* Fixed layout with the shared widths (lead-cells.tsx) keeps every dashboard table's columns aligned. */}
      <Table className="w-full table-fixed text-left text-sm">
        <LeadTableHeader second="Status" />
        <TableBody>
          {rows.map((row) => (
            <Fragment key={row.lead_id}>
              <TableRow className="border-t align-top hover:bg-muted/40">
                <ClinicContactCell row={row} />
                <TableCell className={LEAD_CELL_CLASS}>
                  <StatusPill row={row} />
                  {/* Directly under the status, the same place it opens column 2 in every table (SNX-90). */}
                  {row.insight?.urgency && (
                    <div className="mt-1">
                      <UrgencyBadge insight={row.insight} />
                    </div>
                  )}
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
                </TableCell>
                <NextCell row={row} />
                <LastContactCell row={row} />
                {/* Several actions stack, so a narrow Actions column never squeezes them side by side. */}
                <TableCell className={`${LEAD_CELL_CLASS} space-y-2`}>
                  {!closedInquiry(row) && (
                    <Button variant="outline" size="sm" onClick={() => setEditing(row.lead_id)}>
                      <Pencil aria-hidden="true" />
                      Edit row
                    </Button>
                  )}
                  {row.status_code === "closed" && (
                    <div>
                      <Button variant="outline" size="sm" onClick={() => setReopening(row.lead_id)}>
                        <RotateCcw aria-hidden="true" />
                        Reopen
                      </Button>
                    </div>
                  )}
                  {row.record_type === "inquiry" && row.next_action === "confirm_proposed_name" && (
                    <div>
                      <LeadLink className="underline" leadId={row.lead_id}>
                        Confirm proposed name
                      </LeadLink>
                    </div>
                  )}
                  {row.record_type === "inquiry" &&
                    !closedInquiry(row) &&
                    row.next_action !== "confirm_proposed_name" && (
                      <div>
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
                        <LeadLink className="underline" leadId={row.lead_id}>
                          Review reply and confirm
                        </LeadLink>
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
