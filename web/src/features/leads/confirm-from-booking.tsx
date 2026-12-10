import { useId, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { ClinicMatchBasis, LeadRow } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";

import { DataState } from "./data-state";
import { FieldSelect } from "./field-select";
import { useClinicConfirmation, useClinicMatches, useLeadMeetings } from "./queries";
import { useSwitchLead } from "./lead-location";

const BASIS_TEXT: Record<ClinicMatchBasis, string> = {
  shared_email: "same email",
  exact_name: "same name",
  similar_name: "similar name",
  shared_phone: "same phone number",
};

/**
 * Confirm a booking inquiry's clinic with its booking as evidence (SNX-75; API: SNX-74 confirm-clinic with
 * booking_event_id). The booking form's clinic name is the prospect's own answer, so it plays the role an email reply
 * plays for an email inquiry. Existing clinics that may be this lead are offered first, so a clinic from the workbook
 * import is linked rather than duplicated. Linking keeps that clinic's name: the API refuses a link whose name differs.
 */
export function ConfirmFromBooking({ row }: { row: LeadRow }) {
  const switchLead = useSwitchLead();
  const meetings = useLeadMeetings(row.lead_id);
  const matches = useClinicMatches(row.lead_id);
  const bookings = (meetings.data?.pages.flatMap((page) => page.items) ?? []).filter(
    (m) => m.booking_event_id && m.proposed_clinic_name,
  );
  const [target, setTarget] = useState(""); // "" creates a new clinic; otherwise an existing clinic's id
  const [name, setName] = useState(row.proposed_clinic_name ?? "");
  const [chosenBooking, setChosenBooking] = useState("");
  const [reason, setReason] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [validation, setValidation] = useState("");
  const reviewId = useId();
  const groupName = useId();
  // The inquiry becomes (or joins) a clinic with its own ID: show that clinic in the same dialog.
  const mutation = useClinicConfirmation(row.lead_id, (lead) => switchLead(lead.lead_id));
  // Unless staff pick another, the evidence is the booking whose form proposed the name being confirmed: the latest
  // booked one with that name, as silver takes the proposal from the inquiry's latest booking. The list itself comes
  // in meeting order (upcoming first), which is not booking order, so it is sorted here rather than taking the first.
  const byBookedAt = [...bookings].sort((a, b) =>
    (b.booked_at ?? "").localeCompare(a.booked_at ?? ""),
  );
  const proposedBooking =
    byBookedAt.find((m) => m.proposed_clinic_name === row.proposed_clinic_name) ?? byBookedAt[0];
  const booking = chosenBooking || proposedBooking?.booking_event_id || "";
  const linked = matches.data?.items.find((m) => m.clinic_id === target);

  function choose(value: string) {
    setTarget(value);
    const clinic = matches.data?.items.find((m) => m.clinic_id === value);
    setName(clinic ? clinic.clinic_name : (row.proposed_clinic_name ?? ""));
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!name.trim() || !booking || !reason.trim() || !reviewed) {
      setValidation(
        "Enter the clinic name, choose the booking, give a reason and confirm your review.",
      );
      return;
    }
    setValidation("");
    mutation.mutate({
      version: row.version,
      clinic_name: name.trim(),
      clinic_id: target || undefined,
      booking_event_id: booking,
      reason,
      confirm_source_mapping: true,
    });
  }

  return (
    <form
      noValidate
      onSubmit={submit}
      className="grid gap-4 rounded border p-4"
      aria-label="Confirm proposed clinic name"
    >
      <div>
        <h2 className="text-lg font-semibold">Confirm the clinic from the booking</h2>
        <p className="text-sm text-muted-foreground">
          The booking form proposed <strong>{row.proposed_clinic_name}</strong>
          {row.proposed_contact_person ? `, contact ${row.proposed_contact_person}` : ""}
          {row.proposed_contact_number ? `, ${row.proposed_contact_number}` : ""}. It is a proposal
          until you confirm it.
        </p>
      </div>

      <fieldset className="grid gap-2">
        <legend className="font-medium">Is this an existing clinic?</legend>
        <DataState
          pending={matches.isPending}
          error={matches.error}
          retry={() => void matches.refetch()}
        />
        {matches.data && !matches.data.items.length && (
          <p className="text-sm text-muted-foreground">
            No existing clinic matches this booking by email, name or phone.
          </p>
        )}
        {matches.data?.items.map((match) => (
          <label key={match.clinic_id} className="flex items-start gap-2">
            <input
              type="radio"
              name={groupName}
              value={match.clinic_id}
              checked={target === match.clinic_id}
              onChange={() => choose(match.clinic_id)}
            />
            <span>
              Link to <strong>{match.clinic_name}</strong>{" "}
              <span className="text-muted-foreground">
                ({match.basis.map((b) => BASIS_TEXT[b]).join(", ")})
              </span>
            </span>
          </label>
        ))}
        <label className="flex items-start gap-2">
          <input
            type="radio"
            name={groupName}
            value=""
            checked={target === ""}
            onChange={() => choose("")}
          />
          <span>Create a new clinic</span>
        </label>
      </fieldset>

      <div className="grid gap-1">
        <Label htmlFor={`${groupName}-name`}>Clinic name</Label>
        <Input
          id={`${groupName}-name`}
          required
          maxLength={300}
          value={name}
          readOnly={Boolean(linked)}
          aria-describedby={`${groupName}-name-help`}
          onChange={(e) => setName(e.target.value)}
        />
        <span id={`${groupName}-name-help`} className="text-sm text-muted-foreground">
          {linked
            ? "Linking keeps the existing clinic's name."
            : "Correct the proposed name if the form had a typo."}
        </span>
      </div>

      <DataState
        pending={meetings.isPending}
        error={meetings.error}
        retry={() => void meetings.refetch()}
      />
      <FieldSelect
        label="Booking used as evidence"
        value={booking}
        onChange={setChosenBooking}
        required
        options={[
          { value: "", label: "Select the booking" },
          ...bookings.map((m) => ({
            value: m.booking_event_id as string,
            label: `${formatDateTime(m.starts_at)} — form: ${m.proposed_clinic_name}`,
          })),
        ]}
      />

      <label className="grid gap-1">
        Reason
        <Input
          required
          maxLength={4000}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />
      </label>
      <div className="flex items-center gap-2">
        <Checkbox
          id={reviewId}
          checked={reviewed}
          onCheckedChange={(value) => setReviewed(value === true)}
        />
        <Label htmlFor={reviewId}>
          I reviewed this booking and confirm this person belongs to this clinic.
        </Label>
      </div>
      {validation && <p role="alert">{validation}</p>}
      {mutation.error && (
        <p role="alert">{mutation.error.message} Refresh the record if it changed.</p>
      )}
      <Button disabled={mutation.isPending}>
        {mutation.isPending ? "Confirming…" : "Confirm clinic"}
      </Button>
    </form>
  );
}
