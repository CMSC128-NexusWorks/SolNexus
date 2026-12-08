import { useState, type FormEvent } from "react";
import { useLeadUpdate, useRefreshLeads } from "./queries";
import { Input } from "@/components/ui/input";
import { FieldSelect } from "./field-select";
import { type RowChanges } from "@/lib/api/leads";
import { ApiError } from "@/lib/api/client";
import {
  CLOSE_OUTCOME_LABELS,
  LOST_REASON_LABELS,
  STATUS_LABELS,
  type CloseOutcome,
  type LeadRow,
  type LostReason,
  type StatusCode,
} from "@/lib/api/types";
import { Button } from "@/components/ui/button";

const fields = {
  clinic_name: "Clinic name",
  contact_person: "Contact person",
  contact_number: "Contact number",
  email: "Email",
  // The form uses staff-facing language while keeping the API field name unchanged.
  next_action_date: "Follow up on",
  next_step: "Next step",
  calling_notes: "Notes",
  person_spoken_to: "Person spoken to",
  region: "Region",
  province: "Province",
  municipality: "Municipality",
  address: "Address",
} as const;

/** A draft never mutates cached rows; cancellation discards it and save sends changed fields only. */
export function RowEditor({ row, close }: { row: LeadRow; close: () => void }) {
  const refresh = useRefreshLeads();
  const [draft, setDraft] = useState<RowChanges>({});
  const [reason, setReason] = useState("");
  // Close-outcome problems are shown only after a save attempt, then recomputed live so choosing a value clears them.
  const [triedToSave, setTriedToSave] = useState(false);
  const mutation = useLeadUpdate(row, close);
  const error = mutation.error;
  // Closing records an outcome (gold-analytics-v1.md, D3): won or lost, and why it was lost. An inquiry can only be
  // closed as lost (to win, confirm the clinic first), so its outcome is fixed and only the reason is asked.
  const draftValue = <K extends keyof RowChanges>(key: K) =>
    Object.prototype.hasOwnProperty.call(draft, key) ? draft[key] : row[key];
  const closing = draftValue("status_code") === "closed";
  const outcome: CloseOutcome | null | undefined =
    row.record_type === "inquiry" && closing ? "lost" : draftValue("close_outcome");
  function setStatus(status: StatusCode | null) {
    const next: RowChanges = { ...draft, status_code: status };
    if (status === "closed") {
      if (row.record_type === "inquiry") next.close_outcome = "lost";
    } else {
      // The API rejects an outcome on an open lead and clears the stored one, so the draft drops it too.
      delete next.close_outcome;
      delete next.lost_reason;
    }
    setDraft(next);
  }
  // The same close rules the API applies (writes.apply_close_rules), checked before sending, because the form is
  // noValidate and a select's `required` alone never blocks it. Without this an unanswered "Lost reason" on an inquiry
  // used to fall back to "no response": an invented reason that then counted in the analytics. The rules apply only
  // when the draft closes the lead or touches its outcome, so a legacy closed clinic (no outcome) stays editable.
  const closesNow = draft.status_code === "closed" && row.status_code !== "closed";
  const touchesOutcome = "close_outcome" in draft || "lost_reason" in draft;
  const closeIssues: Partial<Record<"close_outcome" | "lost_reason", string>> = {};
  if (closing && (closesNow || touchesOutcome)) {
    if (!outcome) closeIssues.close_outcome = "Choose won or lost";
    else if (outcome === "lost" && !draftValue("lost_reason"))
      closeIssues.lost_reason = "Choose why the lead was lost";
  }
  const apiIssue = (field: string) => {
    const issue =
      error instanceof ApiError ? error.details.find((d) => d.field === field) : undefined;
    return issue && (issue.reason ?? issue.message);
  };
  const fieldError = (field: "close_outcome" | "lost_reason") =>
    (triedToSave ? closeIssues[field] : undefined) ?? apiIssue(field);
  function submit(e: FormEvent) {
    e.preventDefault();
    setTriedToSave(true);
    if (Object.keys(closeIssues).length > 0) return;
    mutation.mutate({ changes: draft, reason });
  }
  return (
    <form
      noValidate
      onSubmit={submit}
      className="my-3 grid gap-3 rounded-md border bg-muted/30 p-4"
      aria-label={`Edit ${row.clinic_name ?? "inquiry"}`}
    >
      <h3 className="font-semibold">Edit {row.clinic_name ?? "Clinic name unknown"}</h3>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {Object.entries(fields)
          .filter(
            ([field]) =>
              row.record_type === "clinic" ||
              ![
                "clinic_name",
                "person_spoken_to",
                "region",
                "province",
                "municipality",
                "address",
              ].includes(field),
          )
          .map(([field, label]) => {
            const key = field as keyof typeof fields;
            const issue =
              error instanceof ApiError ? error.details.find((d) => d.field === key) : undefined;
            const issueId = `${row.lead_id}-${key}-error`;
            return (
              <label key={key} className="grid gap-1 text-sm">
                {label}
                <Input
                  aria-label={label}
                  className="rounded border bg-background p-2"
                  type={key === "next_action_date" ? "date" : key === "email" ? "email" : "text"}
                  aria-invalid={Boolean(issue)}
                  aria-describedby={issue ? issueId : undefined}
                  maxLength={4000}
                  required={key === "clinic_name"}
                  value={
                    (Object.prototype.hasOwnProperty.call(draft, key) ? draft[key] : row[key]) ?? ""
                  }
                  onChange={(e) => setDraft({ ...draft, [key]: e.target.value || null })}
                />
                {issue && (
                  <span id={issueId} className="text-destructive">
                    {issue.reason ?? issue.message}
                  </span>
                )}
              </label>
            );
          })}
        <FieldSelect
          label="Status"
          value={
            (Object.prototype.hasOwnProperty.call(draft, "status_code")
              ? draft.status_code
              : row.status_code) ?? ""
          }
          onChange={(value) => setStatus((value || null) as StatusCode | null)}
          options={[
            { value: "", label: "Unknown" },
            ...Object.entries(STATUS_LABELS).map(([value, label]) => ({ value, label })),
          ]}
        />
        {closing && row.record_type === "clinic" && (
          <FieldSelect
            label="Outcome"
            required
            error={fieldError("close_outcome")}
            value={outcome ?? ""}
            onChange={(value) => {
              const next: RowChanges = {
                ...draft,
                close_outcome: (value || null) as CloseOutcome | null,
              };
              if (value !== "lost") next.lost_reason = null;
              setDraft(next);
            }}
            options={[
              { value: "", label: "Choose won or lost" },
              ...Object.entries(CLOSE_OUTCOME_LABELS).map(([value, label]) => ({ value, label })),
            ]}
          />
        )}
        {closing && row.record_type === "inquiry" && (
          <p className="self-end text-sm text-muted-foreground">
            An inquiry closes as lost. To record a win, confirm the clinic name first.
          </p>
        )}
        {closing && outcome === "lost" && (
          <FieldSelect
            label="Lost reason"
            required
            error={fieldError("lost_reason")}
            value={(draftValue("lost_reason") as LostReason | null | undefined) ?? ""}
            onChange={(value) =>
              setDraft({ ...draft, lost_reason: (value || null) as LostReason | null })
            }
            options={[
              { value: "", label: "Choose a reason" },
              ...Object.entries(LOST_REASON_LABELS).map(([value, label]) => ({ value, label })),
            ]}
          />
        )}
        <label className="grid gap-1 text-sm">
          Reason (required for a name correction)
          <Input
            className="rounded border bg-background p-2"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </label>
      </div>
      {error && (
        <div role="alert">
          {error instanceof ApiError && error.isConflict
            ? "Someone changed this row. Refresh before retrying; your draft has not been saved."
            : error.message}
          {error instanceof ApiError &&
            error.details.map((d, i) => (
              <p key={i}>
                {d.field}: {d.reason ?? (d as { message?: string }).message}
              </p>
            ))}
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
            mutation.isPending ||
            Object.keys(draft).length === 0 ||
            (error instanceof ApiError && error.isConflict)
          }
        >
          {mutation.isPending ? "Saving…" : "Save row"}
        </Button>
        <Button variant="outline" type="button" disabled={mutation.isPending} onClick={close}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
