import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { FieldSelect } from "./field-select";
import { ApiError } from "@/lib/api/client";
import { createClinic, type ManualClinic } from "@/lib/api/leads";
import { STATUS_LABELS, type StatusCode } from "@/lib/api/types";
import { leadKeys } from "./queries";
import { LEAD_PARAM } from "./lead-location";

const editableStatuses = Object.entries(STATUS_LABELS).filter(([code]) => code !== "closed");

/** Add a named outbound clinic before any channel identity exists; later messages still need staff confirmation. */
export function AddClinicPage() {
  const navigate = useNavigate();
  const client = useQueryClient();
  const [values, setValues] = useState({
    clinic_name: "",
    contact_person: "",
    contact_number: "",
    email: "",
    status_code: "",
    next_action_date: "",
    discovery_source: "",
  });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const mutation = useMutation({
    mutationFn: createClinic,
    onSuccess: async (lead) => {
      await client.invalidateQueries({ queryKey: leadKeys.all });
      toast.success("Clinic added to your leads");
      // Land on the dashboard with the new clinic's dialog open, as if staff had clicked it in the list.
      navigate({ pathname: "/", search: `?${LEAD_PARAM}=${encodeURIComponent(lead.lead_id)}` });
    },
    onError: (error: Error) => {
      if (error instanceof ApiError && error.status === 422) {
        const next: Record<string, string> = {};
        for (const detail of error.details) {
          if (detail.field) next[detail.field] = detail.reason ?? error.message;
        }
        if (Object.keys(next).length) setErrors(next);
        else toast.error(error.message);
      } else toast.error(error.message || "Couldn't add clinic. Try again.");
    },
  });

  function field(name: keyof typeof values, value: string) {
    setValues((current) => ({ ...current, [name]: value }));
    setErrors((current) => ({ ...current, [name]: "" }));
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next: Record<string, string> = {};
    if (!values.clinic_name.trim()) next.clinic_name = "Enter a clinic name.";
    if (values.email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(values.email.trim()))
      next.email = "Enter a valid email address.";
    setErrors(next);
    if (Object.keys(next).length) return;

    const body: ManualClinic = {
      clinic_name: values.clinic_name.trim(),
      contact_person: values.contact_person.trim() || null,
      contact_number: values.contact_number.trim() || null,
      email: values.email.trim() || null,
      status_code: (values.status_code || null) as StatusCode | null,
      next_action_date: values.next_action_date || null,
      // Keep discovery source as staff-entered context rather than inventing an unapproved enum.
      discovery_source: values.discovery_source.trim() || null,
    };
    mutation.mutate(body);
  }

  return (
    <div className="mx-auto grid max-w-3xl gap-6">
      <header>
        <p className="text-sm text-muted-foreground">Outbound lead</p>
        <h1 className="text-3xl font-semibold">Add clinic</h1>
        <p className="mt-2 text-sm text-muted-foreground">
          Add a clinic before a conversation arrives. Later messages are linked only after staff
          confirm the source identity.
        </p>
      </header>
      <form
        aria-label="Add clinic"
        noValidate
        onSubmit={submit}
        className="grid gap-5 rounded-lg border p-5"
      >
        <div className="grid gap-1 text-sm">
          <Label htmlFor="clinic_name">
            Clinic name <span aria-hidden="true">*</span>
          </Label>
          <Input
            id="clinic_name"
            name="clinic_name"
            maxLength={300}
            required
            value={values.clinic_name}
            aria-invalid={Boolean(errors.clinic_name)}
            aria-describedby={errors.clinic_name ? "clinic_name-error" : undefined}
            onChange={(event) => field("clinic_name", event.target.value)}
          />
          {errors.clinic_name && (
            <p id="clinic_name-error" role="alert" className="text-destructive">
              {errors.clinic_name}
            </p>
          )}
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          {(["contact_person", "contact_number", "email"] as const).map((name) => (
            <div key={name} className="grid gap-1 text-sm">
              <Label htmlFor={name}>
                {name === "contact_person"
                  ? "Contact person"
                  : name === "contact_number"
                    ? "Contact number"
                    : "Email address"}
              </Label>
              <Input
                id={name}
                name={name}
                type={name === "email" ? "email" : "text"}
                maxLength={4000}
                value={values[name]}
                aria-invalid={Boolean(errors[name])}
                onChange={(event) => field(name, event.target.value)}
              />
              {errors[name] && (
                <p role="alert" className="text-destructive">
                  {errors[name]}
                </p>
              )}
            </div>
          ))}
          <FieldSelect
            label="Status"
            value={values.status_code}
            onChange={(value) => field("status_code", value)}
            options={[
              { value: "", label: "Unknown" },
              ...editableStatuses.map(([value, label]) => ({ value, label })),
            ]}
          />
          <div className="grid gap-1 text-sm">
            <Label htmlFor="next_action_date">Follow up on</Label>
            <Input
              id="next_action_date"
              name="next_action_date"
              type="date"
              value={values.next_action_date}
              onChange={(event) => field("next_action_date", event.target.value)}
            />
          </div>
          <div className="grid gap-1 text-sm sm:col-span-2">
            <Label htmlFor="discovery_source">How did you find this clinic?</Label>
            <Input
              id="discovery_source"
              name="discovery_source"
              maxLength={300}
              value={values.discovery_source}
              onChange={(event) => field("discovery_source", event.target.value)}
              placeholder="Referral, event, website…"
            />
          </div>
        </div>
        <div className="flex flex-wrap justify-end gap-2">
          <Button type="button" variant="outline" asChild>
            <Link to="/">Cancel</Link>
          </Button>
          <Button type="submit" disabled={mutation.isPending}>
            {mutation.isPending ? "Adding…" : "Add clinic"}
          </Button>
        </div>
      </form>
    </div>
  );
}
