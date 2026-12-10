import { useId, useState, type FormEvent, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  STATUS_LABELS,
  type FieldReview,
  type ImportDecisionRequest,
  type ImportRowResult,
  type StatusCode,
} from "@/lib/api/types";

import { basisLabel, fieldLabel, isReviewConflict, reviewErrorMessage } from "./labels";
import { useFieldReviewResolution, useImportDecision } from "./queries";
import { LeadLink } from "@/features/leads/lead-link";

/**
 * SNX-66: staff decide what a workbook import held back, from its results page (docs/workbook-import.md, "Staff
 * review"). Every decision and resolution needs a reason, because each is audited. When another staff member got
 * there first (409), the batch is reloaded and the page says so through `onNotice`: the form being filled in may be
 * gone after the reload, so the message cannot live inside it.
 */
export type Notice = { kind: "saved" | "conflict"; text: string };

export interface HeldGroup {
  /** 1, 2, 3… in the order the groups first appear, as numbered in the Held for review table. */
  number: number;
  rows: ImportRowResult[];
}

type Choice = "" | "same" | "link" | "separate" | "reject";

const OTHER = "__other__";

/** One review group's decision form. */
export function GroupDecision({
  batchId,
  group,
  onNotice,
}: {
  batchId: string;
  group: HeldGroup;
  onNotice: (notice: Notice) => void;
}) {
  const id = useId();
  const mutation = useImportDecision(batchId);
  const { rows } = group;
  const single = rows.length === 1;
  // The spellings the rows use. Only when they differ must staff choose one (the API answers clinic_name_conflict).
  const names = [
    ...new Set(rows.map((row) => row.proposed_fields?.clinic_name).filter((n): n is string => !!n)),
  ];
  // Clinics the rows may already be: an earlier import's clinic, or the clinic a decided group member became.
  const clinics = [
    ...new Map(
      rows
        .flatMap((row) => row.candidates)
        .filter((c) => c.clinic_id)
        .map((c) => [c.clinic_id as string, c]),
    ).values(),
  ];
  const [choice, setChoice] = useState<Choice>("");
  const [name, setName] = useState(names[0] ?? OTHER);
  const [otherName, setOtherName] = useState("");
  const [clinicId, setClinicId] = useState(clinics[0]?.clinic_id ?? "");
  const [reason, setReason] = useState("");
  const [tried, setTried] = useState(false);

  const chosenName = name === OTHER ? otherName.trim() : name;
  const needsName = choice === "same" && names.length !== 1;
  const problems = {
    choice: choice ? null : "Choose what these rows are",
    name: needsName && !chosenName ? "Choose or type the clinic name" : null,
    clinic: choice === "link" && !clinicId ? "Choose the clinic" : null,
    reason: reason.trim() ? null : "Say why",
  };
  const problem = (key: keyof typeof problems) => (tried ? problems[key] : null);

  function decisions(): ImportDecisionRequest[] {
    const ids = rows.map((row) => row.import_row_id);
    const why = reason.trim();
    if (choice === "same")
      return [
        {
          import_row_ids: ids,
          action: "create_clinic",
          ...(needsName ? { clinic_name: chosenName } : {}),
          reason: why,
        },
      ];
    if (choice === "link")
      return [{ import_row_ids: ids, action: "link_clinic", clinic_id: clinicId, reason: why }];
    if (choice === "separate")
      return rows.map((row) => ({
        import_row_ids: [row.import_row_id],
        action: "create_clinic" as const,
        reason: why,
      }));
    return [{ import_row_ids: ids, action: "reject", reason: why }];
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    setTried(true);
    if (Object.values(problems).some(Boolean)) return;
    const done = SAVED[choice as Exclude<Choice, "">];
    // mutateAsync, not mutate's per-call callbacks: a saved decision removes this form from the reloaded page,
    // and TanStack skips per-call callbacks once the component has unmounted.
    mutation.mutateAsync(decisions()).then(
      () => onNotice({ kind: "saved", text: `Group ${group.number}: ${done}` }),
      (error: Error) => {
        if (isReviewConflict(error))
          onNotice({ kind: "conflict", text: reviewErrorMessage(error) });
      },
    );
  }

  const error = mutation.error && !isReviewConflict(mutation.error) ? mutation.error : null;
  const title = names[0] ?? "Clinic name missing";
  return (
    <form
      noValidate
      onSubmit={submit}
      aria-label={`Decide group ${group.number}`}
      className="grid gap-3 rounded-md border p-4"
    >
      <h3 className="font-semibold">
        Group {group.number}: {title} ({rows.length} {single ? "row" : "rows"})
      </h3>
      <ul className="grid gap-1 text-sm">
        {rows.map((row) => (
          <li key={row.import_row_id}>
            {row.sheet} row {row.row}:{" "}
            {[
              row.proposed_fields?.clinic_name,
              row.proposed_fields?.contact_number,
              row.proposed_fields?.email,
            ]
              .filter(Boolean)
              .join(" · ") || "no clinic details"}
          </li>
        ))}
      </ul>

      <fieldset
        className="grid gap-2"
        aria-describedby={problem("choice") ? `${id}-choice` : undefined}
      >
        <legend className="font-medium">What are these rows?</legend>
        <Radio name={`${id}-choice`} value="same" checked={choice === "same"} onChange={setChoice}>
          {single ? "A new clinic" : "The same clinic, new to SolNexus"}
        </Radio>
        <Radio
          name={`${id}-choice`}
          value="link"
          checked={choice === "link"}
          onChange={setChoice}
          disabled={!clinics.length}
        >
          {single ? "An existing clinic" : "The same clinic, already in SolNexus"}
          {!clinics.length && (
            <span className="text-muted-foreground"> (no existing clinic matches these rows)</span>
          )}
        </Radio>
        {!single && (
          <Radio
            name={`${id}-choice`}
            value="separate"
            checked={choice === "separate"}
            onChange={setChoice}
          >
            Different clinics: create one for each row
          </Radio>
        )}
        <Radio
          name={`${id}-choice`}
          value="reject"
          checked={choice === "reject"}
          onChange={setChoice}
        >
          Not a lead: don&apos;t import {single ? "it" : "them"}
        </Radio>
        {problem("choice") && (
          <p id={`${id}-choice`} className="text-sm text-destructive">
            {problem("choice")}
          </p>
        )}
      </fieldset>

      {needsName && (
        <fieldset className="grid gap-2">
          <legend className="font-medium">The rows spell the clinic name differently. Use:</legend>
          {names.map((value) => (
            <Radio
              key={value}
              name={`${id}-name`}
              value={value}
              checked={name === value}
              onChange={setName}
            >
              {value}
            </Radio>
          ))}
          <Radio name={`${id}-name`} value={OTHER} checked={name === OTHER} onChange={setName}>
            Another name
          </Radio>
          {name === OTHER && (
            <Input
              aria-label="Clinic name"
              maxLength={2000}
              value={otherName}
              onChange={(e) => setOtherName(e.target.value)}
            />
          )}
          {problem("name") && <p className="text-sm text-destructive">{problem("name")}</p>}
        </fieldset>
      )}

      {choice === "link" && (
        <fieldset className="grid gap-2">
          <legend className="font-medium">Which clinic?</legend>
          {clinics.map((clinic) => (
            <Radio
              key={clinic.clinic_id}
              name={`${id}-clinic`}
              value={clinic.clinic_id as string}
              checked={clinicId === clinic.clinic_id}
              onChange={setClinicId}
            >
              {clinic.clinic_name ?? "Existing clinic"}{" "}
              <span className="text-muted-foreground">
                ({clinic.basis.map(basisLabel).join(", ")})
              </span>
            </Radio>
          ))}
          {problem("clinic") && <p className="text-sm text-destructive">{problem("clinic")}</p>}
        </fieldset>
      )}

      <ReasonInput value={reason} onChange={setReason} problem={problem("reason")} />
      {error && <p role="alert">{reviewErrorMessage(error)}</p>}
      <div>
        <Button disabled={mutation.isPending}>
          {mutation.isPending ? "Saving…" : "Save decision"}
        </Button>
      </div>
    </form>
  );
}

const SAVED: Record<Exclude<Choice, "">, string> = {
  same: "created as one new clinic.",
  link: "linked to the existing clinic.",
  separate: "created as separate clinics.",
  reject: "not imported.",
};

/**
 * One field the rows disagreed on (or that disagrees with the clinic). Staff pick a row's value, type a corrected
 * one, or leave the field empty. Resolving is an audited row edit, sent with the clinic version as loaded.
 */
export function FieldReviewForm({
  batchId,
  review,
  onNotice,
}: {
  batchId: string;
  review: FieldReview;
  onNotice: (notice: Notice) => void;
}) {
  const id = useId();
  const mutation = useFieldReviewResolution(batchId);
  const values = [
    ...new Set(
      review.candidate_rows.map((row) => row.value).filter((v): v is string => v !== null),
    ),
  ];
  const [picked, setPicked] = useState(values[0] ?? OTHER);
  const [typed, setTyped] = useState("");
  const [reason, setReason] = useState("");
  const [tried, setTried] = useState(false);
  const EMPTY = "__empty__";
  const label = fieldLabel(review.field_name);
  const value = picked === EMPTY ? null : picked === OTHER ? typed.trim() || null : picked;
  const problems = {
    value:
      picked === OTHER && !typed.trim()
        ? `Type the ${label.toLowerCase()}, or leave it empty`
        : null,
    reason: reason.trim() ? null : "Say why",
  };
  const problem = (key: keyof typeof problems) => (tried ? problems[key] : null);
  const show = (v: string | null) =>
    v === null
      ? "empty"
      : review.field_name === "status_code"
        ? (STATUS_LABELS[v as StatusCode] ?? v)
        : v;

  function submit(e: FormEvent) {
    e.preventDefault();
    setTried(true);
    if (Object.values(problems).some(Boolean) || review.clinic_version === null) return;
    // As above: a resolved review disappears from the reloaded page, so the notice cannot wait on this form.
    mutation
      .mutateAsync({
        reviewId: review.review_id,
        body: { value, reason: reason.trim(), clinic_version: review.clinic_version },
      })
      .then(
        () => onNotice({ kind: "saved", text: `${label} saved as ${show(value)}.` }),
        (error: Error) => {
          if (isReviewConflict(error))
            onNotice({ kind: "conflict", text: reviewErrorMessage(error) });
        },
      );
  }

  const error = mutation.error && !isReviewConflict(mutation.error) ? mutation.error : null;
  return (
    <form
      noValidate
      onSubmit={submit}
      aria-label={`Resolve ${label}`}
      className="grid gap-3 rounded-md border p-4"
    >
      <h3 className="font-semibold">{label}</h3>
      <p className="text-sm">
        {/* current_value may be a dashboard edit made after the review opened, so say what is there now. */}
        {review.current_value === null ? (
          <>The clinic has no {label.toLowerCase()} yet.</>
        ) : (
          <>
            The clinic&apos;s {label.toLowerCase()} is now{" "}
            <strong>{show(review.current_value)}</strong>.
          </>
        )}{" "}
        {review.clinic_id && (
          <LeadLink className="underline" leadId={review.clinic_id}>
            Open the clinic
          </LeadLink>
        )}
      </p>
      <fieldset className="grid gap-2">
        <legend className="font-medium">Keep</legend>
        {values.map((v) => (
          <Radio key={v} name={`${id}-value`} value={v} checked={picked === v} onChange={setPicked}>
            {show(v)}{" "}
            <span className="text-muted-foreground">
              (
              {review.candidate_rows
                .filter((row) => row.value === v)
                .map((row) => `${row.sheet} row ${row.row}`)
                .join(", ")}
              )
            </span>
          </Radio>
        ))}
        <Radio name={`${id}-value`} value={OTHER} checked={picked === OTHER} onChange={setPicked}>
          A corrected value
        </Radio>
        {picked === OTHER && (
          <Input
            aria-label={`Corrected ${label.toLowerCase()}`}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
          />
        )}
        <Radio name={`${id}-value`} value={EMPTY} checked={picked === EMPTY} onChange={setPicked}>
          Leave it empty
        </Radio>
        {problem("value") && <p className="text-sm text-destructive">{problem("value")}</p>}
      </fieldset>
      <ReasonInput value={reason} onChange={setReason} problem={problem("reason")} />
      {review.clinic_version === null && (
        <p role="status">This field has no clinic to update yet. Decide its rows first.</p>
      )}
      {error && <p role="alert">{reviewErrorMessage(error)}</p>}
      <div>
        <Button disabled={mutation.isPending || review.clinic_version === null}>
          {mutation.isPending ? "Saving…" : `Save ${label.toLowerCase()}`}
        </Button>
      </div>
    </form>
  );
}

function Radio<T extends string>({
  name,
  value,
  checked,
  onChange,
  disabled,
  children,
}: {
  name: string;
  value: T;
  checked: boolean;
  onChange: (value: T) => void;
  disabled?: boolean;
  children: ReactNode;
}) {
  return (
    <label className="flex items-start gap-2">
      <input
        type="radio"
        className="mt-1"
        name={name}
        value={value}
        checked={checked}
        disabled={disabled}
        onChange={() => onChange(value)}
      />
      <span>{children}</span>
    </label>
  );
}

function ReasonInput({
  value,
  onChange,
  problem,
}: {
  value: string;
  onChange: (value: string) => void;
  problem: string | null;
}) {
  const id = useId();
  return (
    <div className="grid gap-1">
      <label htmlFor={id} className="text-sm font-medium">
        Reason
      </label>
      <Input
        id={id}
        maxLength={1000}
        value={value}
        aria-invalid={problem ? true : undefined}
        aria-describedby={problem ? `${id}-problem` : undefined}
        onChange={(e) => onChange(e.target.value)}
      />
      {problem && (
        <p id={`${id}-problem`} className="text-sm text-destructive">
          {problem}
        </p>
      )}
    </div>
  );
}
