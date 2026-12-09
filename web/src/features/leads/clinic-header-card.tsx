import { useState } from "react";
import { Mail, Pencil, RotateCcw } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { type LeadRow } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";

import { SUGGESTED_ACTIONS } from "./follow-up";
import { RowEditor } from "./row-editor";
import { UrgencyBadge } from "./insight";
import { ReopenLead } from "./reopen-lead";
import { statusLabel } from "./status-label";

/** Keep a clinic's identity and operational context together without presenting a one-row data table. */
export function ClinicHeaderCard({ lead }: { lead: LeadRow }) {
  const [editing, setEditing] = useState(false);
  const [reopening, setReopening] = useState(false);
  // An inquiry closed as lost is read-only until reopened (SNX-83): Reopen replaces Edit.
  const closedInquiry = lead.record_type === "inquiry" && lead.status_code === "closed";
  const name = lead.clinic_name ?? lead.proposed_clinic_name ?? "Clinic name unknown";
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div className="grid gap-2">
          <CardTitle className="text-xl">{name}</CardTitle>
          {!lead.clinic_name && lead.proposed_clinic_name && (
            <Badge variant="outline" className="w-fit">
              Proposed · from booking form
            </Badge>
          )}
          <p className="text-sm text-muted-foreground">
            {lead.contact_person || "Contact person unknown"}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {lead.status_code === "closed" && (
            <Button variant="outline" onClick={() => setReopening((value) => !value)}>
              <RotateCcw aria-hidden="true" />
              Reopen
            </Button>
          )}
          {!closedInquiry && (
            <Button variant="outline" onClick={() => setEditing((value) => !value)}>
              <Pencil aria-hidden="true" />
              {editing ? "Close editor" : "Edit clinic"}
            </Button>
          )}
        </div>
      </CardHeader>
      <CardContent className="grid gap-5">
        <dl className="grid min-w-0 gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-3">
          <div className="min-w-0">
            <dt className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
              Status
            </dt>
            <dd className="break-words">
              {statusLabel(lead)}
              {lead.suggested_action && (
                <div className="text-sm text-muted-foreground">
                  Suggested: {SUGGESTED_ACTIONS[lead.suggested_action].label}
                </div>
              )}
              <UrgencyBadge insight={lead.insight} />
            </dd>
          </div>
          <div className="min-w-0">
            <dt className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
              Phone
            </dt>
            <dd className="break-words">{lead.contact_number ?? "Phone unknown"}</dd>
          </div>
          <div className="min-w-0">
            <dt className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
              Email
            </dt>
            <dd className="break-words">{lead.email ?? "Email unknown"}</dd>
          </div>
          {lead.pending_projection && (
            <div className="min-w-0 text-sm text-muted-foreground">Staff changes pending sync</div>
          )}
          <div className="min-w-0">
            <dt className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
              Suggested topic
            </dt>
            <dd className="break-words">{lead.latest_topic ?? "No suggested topic"}</dd>
          </div>
          <div className="min-w-0">
            <dt className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
              Next step
            </dt>
            <dd className="break-words">{lead.next_step ?? "No next step"}</dd>
          </div>
          <div className="min-w-0">
            <dt className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
              Follow up on
            </dt>
            <dd className="font-mono text-sm">{lead.next_action_date ?? "Not scheduled"}</dd>
          </div>
          <div className="min-w-0">
            <dt className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
              Next meeting
            </dt>
            <dd className="break-words">
              {lead.next_meeting_at ? formatDateTime(lead.next_meeting_at) : "No meeting booked"}
            </dd>
          </div>
          <div className="min-w-0">
            <dt className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
              Last contact
            </dt>
            <dd className="break-words">
              {lead.last_contact_at
                ? new Date(lead.last_contact_at).toLocaleString("en-PH", {
                    timeZone: "Asia/Manila",
                  })
                : "No dated contact"}
            </dd>
          </div>
          <div className="min-w-0">
            <dt className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
              Channel
            </dt>
            <dd className="break-words">
              {lead.channels?.length
                ? lead.channels.map((channel) => (
                    <span key={channel} className="mr-2 inline-flex items-center gap-1">
                      <Mail aria-hidden="true" className="size-3.5" />
                      {channel}
                    </span>
                  ))
                : "No channel recorded"}
            </dd>
          </div>
          <div className="min-w-0 sm:col-span-2 lg:col-span-3">
            <dt className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
              Address
            </dt>
            <dd className="break-words">
              {[lead.address, lead.municipality, lead.province, lead.region]
                .filter(Boolean)
                .join(", ") || "No address recorded"}
            </dd>
          </div>
        </dl>
        {editing && <RowEditor row={lead} close={() => setEditing(false)} />}
        {reopening && (
          <ReopenLead
            row={lead}
            name={lead.clinic_name ?? "Clinic name unknown"}
            close={() => setReopening(false)}
          />
        )}
      </CardContent>
    </Card>
  );
}
