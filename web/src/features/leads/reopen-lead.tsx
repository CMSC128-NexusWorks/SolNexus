import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ApiError } from "@/lib/api/client";
import { STATUS_LABELS, type LeadRow, type StatusCode } from "@/lib/api/types";
import { manilaDate } from "@/lib/format";
import { FieldSelect } from "./field-select";
import { useLeadReopen } from "./queries";
import { LeadLink } from "./lead-link";

type OpenStatus = Exclude<StatusCode, "closed">;
const OPEN_STATUSES = Object.entries(STATUS_LABELS)
  .filter(([value]) => value !== "closed")
  .map(([value, label]) => ({ value, label }));

/**
 * Reopen a closed lead (SNX-83). Like accepting a suggestion, the form shows the change before saving: status
 * Follow-up needed and Follow up on today (Manila), so the lead lands in Due today; both stay editable. The reason is
 * required and prefilled, because the audit records why a close was undone.
 */
export function ReopenLead({
  row,
  name,
  close,
}: {
  row: LeadRow;
  name: string;
  close: () => void;
}) {
  const [status, setStatus] = useState<OpenStatus>("follow_up_needed");
  const [followUp, setFollowUp] = useState(manilaDate(new Date()));
  const [reason, setReason] = useState("Reopened");
  const mutation = useLeadReopen(row, close);
  const error = mutation.error;
  // The sender wrote again after the close, so the sync already opened a new inquiry: point staff to it instead.
  const openInquiry =
    error instanceof ApiError && error.code === "open_inquiry_exists"
      ? error.details[0]?.reason
      : undefined;
  const missing = !reason.trim() || !followUp;
  function submit(e: FormEvent) {
    e.preventDefault();
    if (!missing)
      mutation.mutate({ status_code: status, next_action_date: followUp, reason: reason.trim() });
  }
  return (
    <form
      noValidate
      onSubmit={submit}
      className="my-3 grid gap-3 rounded-md border bg-muted/30 p-4"
      aria-label={`Reopen ${name}`}
    >
      <h3 className="font-semibold">Reopen {name}</h3>
      <p className="text-sm text-muted-foreground">
        It returns to the open lists and its close outcome is cleared. Its next close decides the
        outcome.
      </p>
      <div className="grid gap-3 sm:grid-cols-3">
        <FieldSelect
          label="Status"
          value={status}
          onChange={(value) => setStatus(value as OpenStatus)}
          options={OPEN_STATUSES}
          required
        />
        <label className="grid gap-1 text-sm">
          Follow up on
          <Input
            type="date"
            className="rounded border bg-background p-2"
            required
            value={followUp}
            onChange={(e) => setFollowUp(e.target.value)}
          />
        </label>
        <label className="grid gap-1 text-sm">
          Reason
          <Input
            className="rounded border bg-background p-2"
            required
            maxLength={4000}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </label>
      </div>
      {error && (
        <div role="alert">
          {openInquiry ? (
            <>
              This sender already has an open inquiry.{" "}
              <LeadLink className="underline" leadId={openInquiry}>
                Open that inquiry
              </LeadLink>
            </>
          ) : error instanceof ApiError && error.isConflict ? (
            "Someone changed this row. Refresh before retrying; nothing has been saved."
          ) : (
            error.message
          )}
        </div>
      )}
      <div className="flex gap-2">
        <Button disabled={mutation.isPending || missing}>
          {mutation.isPending ? "Reopening…" : "Reopen lead"}
        </Button>
        <Button variant="outline" type="button" disabled={mutation.isPending} onClick={close}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
