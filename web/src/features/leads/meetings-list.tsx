import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { Meeting } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";

import { DataState } from "./data-state";
import { useLeadMeetings } from "./queries";

const STATUS_TEXT: Record<Meeting["status"], string> = {
  scheduled: "Scheduled",
  tentative: "Tentative",
  cancelled: "Cancelled",
};

/** Upcoming means what the API means: not cancelled and still to start. */
function isUpcoming(meeting: Meeting, now: Date) {
  return (
    meeting.status !== "cancelled" &&
    meeting.starts_at !== null &&
    new Date(meeting.starts_at) > now
  );
}

function rescheduled(count: number) {
  if (count === 0) return null;
  return count === 1 ? "Rescheduled once" : `Rescheduled ${count} times`;
}

/**
 * A lead's calendar meetings (SNX-75; API: GET /leads/{lead_id}/meetings). Upcoming first, then past and cancelled,
 * as the API orders them. Status is always written out and a cancelled meeting is also struck through, so nothing
 * depends on colour alone. Only the contract's fields are shown: no titles, guests or meeting links exist here.
 */
export function MeetingsList({ leadId }: { leadId: string }) {
  const meetings = useLeadMeetings(leadId);
  const items = meetings.data?.pages.flatMap((page) => page.items) ?? [];
  const now = new Date();
  const upcoming = items.filter((m) => isUpcoming(m, now));
  const rest = items.filter((m) => !isUpcoming(m, now));
  return (
    <section aria-labelledby="meetings-heading" className="grid gap-3">
      <h2 id="meetings-heading" className="text-lg font-semibold">
        Meetings
      </h2>
      <DataState
        pending={meetings.isPending}
        error={meetings.error}
        retry={() => void meetings.refetch()}
      />
      {meetings.data && !items.length && <p role="status">No meetings booked.</p>}
      {(
        [
          ["Upcoming", upcoming],
          ["Past and cancelled", rest],
        ] as const
      ).map(
        ([title, group]) =>
          group.length > 0 && (
            <div key={title} className="grid gap-2">
              <h3 className="font-medium">{title}</h3>
              <ol className="grid gap-2" aria-label={`${title} meetings`}>
                {group.map((m) => (
                  <li key={m.meeting_id} className="rounded border p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant={m.status === "cancelled" ? "outline" : "secondary"}>
                        {STATUS_TEXT[m.status]}
                      </Badge>
                      <span
                        className={
                          m.status === "cancelled"
                            ? "text-muted-foreground line-through"
                            : undefined
                        }
                      >
                        {formatDateTime(m.starts_at)}
                        {m.event_timezone && m.event_timezone !== "Asia/Manila"
                          ? ` (Manila time; booked in ${m.event_timezone})`
                          : ""}
                      </span>
                      {rescheduled(m.reschedule_count) && (
                        <span className="text-muted-foreground">
                          · {rescheduled(m.reschedule_count)}
                        </span>
                      )}
                    </div>
                    <p className="text-sm text-muted-foreground">
                      {m.is_calendly ? "Booked through Calendly" : "Calendar event"}
                      {m.booked_at ? ` on ${formatDateTime(m.booked_at)}` : ""}
                      {m.proposed_clinic_name
                        ? ` · Booking form clinic name: ${m.proposed_clinic_name}`
                        : ""}
                    </p>
                  </li>
                ))}
              </ol>
            </div>
          ),
      )}
      {meetings.hasNextPage && (
        <Button
          variant="outline"
          disabled={meetings.isFetchingNextPage}
          onClick={() => void meetings.fetchNextPage()}
        >
          Load more meetings
        </Button>
      )}
    </section>
  );
}
