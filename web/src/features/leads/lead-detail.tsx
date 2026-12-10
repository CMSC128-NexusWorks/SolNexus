import { useLead, useLeadHistory } from "./queries";
import { Button } from "@/components/ui/button";
import { DataState } from "./data-state";
import { ClinicHeaderCard } from "./clinic-header-card";
import { ConfirmClinic } from "./confirm-clinic";
import { ConfirmFromBooking } from "./confirm-from-booking";
import { MeetingsList } from "./meetings-list";
import { InsightCard } from "./insight";

/**
 * The body of a lead's dialog (see `lead-dialog.tsx`); the dialog supplies the title. History paginates separately.
 * Meetings (SNX-75) sit in the same history panel. A booking inquiry is confirmed from its booking; the email-reply
 * confirmation stays available for it too.
 */
export function LeadDetail({ leadId }: { leadId: string }) {
  const lead = useLead(leadId);
  const history = useLeadHistory(leadId);
  const messages = history.data?.pages.flatMap((p) => p.items) ?? [];
  // The inquiry row while it is open; a closed inquiry is read-only until reopened (SNX-83).
  const openInquiry =
    lead.data?.record_type === "inquiry" && lead.data.status_code !== "closed"
      ? lead.data
      : undefined;
  return (
    <div className="grid gap-6">
      <DataState pending={lead.isPending} error={lead.error} retry={() => void lead.refetch()} />
      {lead.data && <ClinicHeaderCard lead={lead.data} />}
      {lead.data && <InsightCard insight={lead.data.insight} />}
      <MeetingsList leadId={leadId} />
      <section aria-labelledby="history-heading" className="grid gap-3">
        <h2 id="history-heading" className="text-lg font-semibold">
          Interaction history
        </h2>
        <DataState
          pending={history.isPending}
          error={history.error}
          retry={() => void history.refetch()}
        />
        {history.data && !messages.length && <p role="status">No recorded interactions.</p>}
        <ol className="grid gap-3">
          {messages.map((m) => (
            <li key={m.raw_message_id} className="rounded border p-4">
              <p className="font-medium">
                {m.channel} · {m.direction} ·{" "}
                {m.event_at
                  ? new Date(m.event_at).toLocaleString("en-PH", { timeZone: "Asia/Manila" })
                  : "Provider time unknown"}
              </p>
              <p>{m.excerpt ?? "No excerpt available"}</p>
              {m.topic && <p>Suggested topic: {m.topic}</p>}
              {m.derived_status_code && <p>Suggested status: {m.derived_status_code}</p>}
              {m.staff_email && <p>Reviewed by {m.staff_email}</p>}
              <details>
                <summary>Source evidence</summary>
                <p>Message: {m.source_message_id ?? m.raw_message_id}</p>
                <p>Account: {m.source_account_id ?? "Not supplied"}</p>
                <p>Raw record: {m.raw_message_id}</p>
              </details>
            </li>
          ))}
        </ol>
        {history.hasNextPage && (
          <Button
            variant="outline"
            disabled={history.isFetchingNextPage}
            onClick={() => void history.fetchNextPage()}
          >
            Load more history
          </Button>
        )}
      </section>
      {/* A closed inquiry is read-only until reopened (SNX-83): its row offers Reopen, nothing to confirm here. */}
      {openInquiry?.proposed_clinic_name && (
        <>
          <ConfirmFromBooking row={openInquiry} />
          <details className="rounded border p-4">
            <summary>Or confirm from a reviewed email reply</summary>
            <ConfirmClinic row={openInquiry} messages={messages} />
          </details>
        </>
      )}
      {openInquiry && !openInquiry.proposed_clinic_name && (
        <ConfirmClinic row={openInquiry} messages={messages} />
      )}
    </div>
  );
}
