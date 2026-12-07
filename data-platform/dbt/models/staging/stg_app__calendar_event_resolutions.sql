-- Current linked / needs_review decision per calendar event, written by the master and (later) staff review.
-- One row per event: (source_account_id, source_calendar_id, source_event_id) is the table's primary key.
select
    source_account_id,
    source_calendar_id,
    source_event_id,
    resolution_status,
    clinic_id,
    review_reason
from {{ source('app', 'calendar_event_resolutions') }}
