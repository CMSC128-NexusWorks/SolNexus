import { Fragment, useState, type FormEvent } from "react";
import { Link, useLocation } from "react-router";
import { Mail } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { ApiError } from "@/lib/api/client";
import type { RowChanges } from "@/lib/api/leads";
import { STATUS_LABELS, type LeadRow, type StatusCode } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";

import { DataState } from "./data-state";
import { FieldSelect } from "./field-select";
import { acceptChanges, acceptReason, SUGGESTED_ACTIONS, WAITING_ON_LABELS } from "./follow-up";
import { useLeadUpdate, useRefreshLeads, useSuggestedLeads } from "./queries";
import { UrgencyBadge } from "./insight";

/**
 * Suggested follow-ups (SNX-75, docs/contracts/lead-follow-up-v1.md): leads whose evidence suggests an action, beside
 * Due today. The suggestion comes from the last silver publication; accepting it is the normal audited row edit,
 * which staff review before saving, and it never changes the suggestion itself (only new evidence does).
 */
export function SuggestedFollowUps() {
  const data = useSuggestedLeads();
  const [accepting, setAccepting] = useState<string | null>(null);
  const location = useLocation();
  const rows = [
    ...new Map(data.data?.pages.flatMap((p) => p.items).map((r) => [r.lead_id, r])).values(),
  ];
  return (
    <section aria-labelledby="heading-suggested" className="grid gap-3">
      <div>
        <h2 id="heading-suggested" className="text-lg font-semibold">
          Suggested follow-ups
        </h2>
        <p className="text-sm text-muted-foreground">
          From bookings and who wrote last. Suggestions only: accepting one is a normal audited edit
          you review before saving.
        </p>
      </div>
      <DataState pending={data.isPending} error={data.error} retry={() => void data.refetch()} />
      {data.data && !data.error && !rows.length && (
        <p role="status" className="rounded border p-5 text-muted-foreground">
          No follow-ups suggested.
        </p>
      )}
      {data.data && !data.error && rows.length > 0 && (
        <div className="rounded-md border">
          {/* Five grouped columns keep the suggestion evidence readable at laptop widths. */}
          <Table className="w-full table-fixed text-left text-sm">
            <TableHeader className="bg-muted">
              <TableRow>
                {[
                  ["Clinic / contact", "w-[22%]"],
                  ["Suggestion", "w-[24%]"],
                  ["Next", "w-[21%]"],
                  ["Last contact", "w-[15%]"],
                  ["Actions", "w-[18%]"],
                ].map(([h, width]) => (
                  <TableHead scope="col" key={h} className={`p-3 ${width}`}>
                    {h}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => {
                const action = row.suggested_action;
                if (!action) return null;
                const name = row.clinic_name ?? row.proposed_clinic_name ?? "Clinic name unknown";
                return (
                  <Fragment key={row.lead_id}>
                    <TableRow className="border-t align-top">
                      <TableCell className="p-3 break-words whitespace-normal">
                        <Link
                          className="font-medium underline underline-offset-4"
                          to={`/leads/${row.lead_id}`}
                          state={{ returnTo: location.pathname + location.search }}
                        >
                          {name}
                        </Link>
                        {!row.clinic_name && row.proposed_clinic_name && (
                          <div className="text-muted-foreground">Proposed · from booking form</div>
                        )}
                        {row.contact_person && <div>{row.contact_person}</div>}
                        <UrgencyBadge insight={row.insight} />
                      </TableCell>
                      <TableCell className="p-3 break-words whitespace-normal">
                        <div className="font-medium">{SUGGESTED_ACTIONS[action].label}</div>
                        <div className="text-muted-foreground">{SUGGESTED_ACTIONS[action].why}</div>
                        <div className="mt-1 text-muted-foreground">
                          {row.waiting_on ? WAITING_ON_LABELS[row.waiting_on] : "—"}
                        </div>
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
                            ? row.channels.map((channel) => (
                                <span key={channel} className="mr-2 inline-flex items-center gap-1">
                                  <Mail aria-hidden="true" className="size-3.5" />
                                  {channel}
                                </span>
                              ))
                            : "No channel recorded"}
                        </div>
                      </TableCell>
                      <TableCell className="p-3 break-words whitespace-normal">
                        <Button
                          variant="outline"
                          // Wraps at tablet width so the Actions column keeps the table on screen (SNX-45).
                          className="h-auto whitespace-normal"
                          aria-label={`Accept suggestion for ${name}`}
                          onClick={() => setAccepting(row.lead_id)}
                        >
                          Accept suggestion
                        </Button>
                      </TableCell>
                    </TableRow>
                    {accepting === row.lead_id && (
                      <TableRow>
                        <TableCell colSpan={5}>
                          <AcceptSuggestion
                            row={row}
                            name={name}
                            close={() => setAccepting(null)}
                          />
                        </TableCell>
                      </TableRow>
                    )}
                  </Fragment>
                );
              })}
            </TableBody>
          </Table>
        </div>
      )}
      {data.hasNextPage && (
        <Button
          variant="outline"
          disabled={data.isFetchingNextPage}
          onClick={() => void data.fetchNextPage()}
        >
          {data.isFetchingNextPage ? "Loading…" : "Load more suggested follow-ups"}
        </Button>
      )}
    </section>
  );
}

/** The proposed edit, prefilled and editable; only values that differ from the row are sent. */
function AcceptSuggestion({ row, name, close }: { row: LeadRow; name: string; close: () => void }) {
  const proposed = acceptChanges(row);
  const [status, setStatus] = useState<string>(proposed.status_code ?? row.status_code ?? "");
  const [nextAction, setNextAction] = useState<string>(
    proposed.next_action_date ?? row.next_action_date ?? "",
  );
  const [reason, setReason] = useState(
    row.suggested_action ? acceptReason(row.suggested_action) : "",
  );
  const refresh = useRefreshLeads();
  const mutation = useLeadUpdate(row, close);
  const changes: RowChanges = {};
  if (status !== (row.status_code ?? ""))
    changes.status_code = (status || null) as StatusCode | null;
  if (nextAction !== (row.next_action_date ?? "")) changes.next_action_date = nextAction || null;
  if (changes.status_code === "closed") {
    // Closing needs an outcome (gold-analytics-v1.md). This form has no outcome picker, and the only suggestion that
    // proposes closing is "Consider closing" (the prospect went quiet), so a close here is lost, no response.
    changes.close_outcome = "lost";
    changes.lost_reason = "no_response";
  }
  const nothingToChange = Object.keys(changes).length === 0;
  const error = mutation.error;
  function submit(e: FormEvent) {
    e.preventDefault();
    if (!nothingToChange) mutation.mutate({ changes, reason });
  }
  return (
    <form
      noValidate
      onSubmit={submit}
      className="my-3 grid gap-3 rounded-md border bg-muted/30 p-4"
      aria-label={`Accept suggestion for ${name}`}
    >
      <h3 className="font-semibold">Accept suggestion for {name}</h3>
      <div className="grid gap-3 sm:grid-cols-3">
        <FieldSelect
          label="Status"
          value={status}
          onChange={setStatus}
          options={[
            { value: "", label: "Unknown" },
            ...Object.entries(STATUS_LABELS).map(([value, label]) => ({ value, label })),
          ]}
        />
        <label className="grid gap-1 text-sm">
          Follow up on
          <Input
            type="date"
            className="rounded border bg-background p-2"
            value={nextAction}
            onChange={(e) => setNextAction(e.target.value)}
          />
        </label>
        <label className="grid gap-1 text-sm">
          Reason
          <Input
            className="rounded border bg-background p-2"
            maxLength={4000}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </label>
      </div>
      {nothingToChange && (
        <p role="status">Nothing to change: this lead already has these values.</p>
      )}
      {error && (
        <div role="alert">
          {error instanceof ApiError && error.isConflict
            ? "Someone changed this row. Refresh before retrying; nothing has been saved."
            : error.message}
          {error instanceof ApiError && error.isConflict && (
            <Button
              type="button"
              variant="outline"
              onClick={async () => {
                await refresh();
                close();
              }}
            >
              Refresh row
            </Button>
          )}
        </div>
      )}
      <div className="flex gap-2">
        <Button
          disabled={
            mutation.isPending || nothingToChange || (error instanceof ApiError && error.isConflict)
          }
        >
          {mutation.isPending ? "Saving…" : "Save follow-up"}
        </Button>
        <Button variant="outline" type="button" disabled={mutation.isPending} onClick={close}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
