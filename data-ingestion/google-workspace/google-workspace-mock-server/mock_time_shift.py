"""Move a whole dataset forward by whole weeks, so a months-long demo history ends in the current week.

Why whole weeks: a demo dataset is written once around a fixed anchor date, but it is shown on whatever day the
presentation happens. Shifting by a whole number of weeks keeps every weekday and every local clock time, so the
story the data tells ("inquiries peak on Monday mornings", "replies were slow before September") survives the shift.
Shifting by an arbitrary duration would move Monday 09:00 inquiries onto, say, Thursday 15:00.

Everything with a time moves: message `sent_at`, event start/end (in LOCAL wall time, the same way a weekly series is
expanded, so daylight-saving zones keep their local times), booking and cancel times, every scripted change, and
`seeded_at`. Occurrence IDs of a series embed the occurrence's start, so scripted changes that name one are
renamed to the shifted occurrence's ID.

The function is pure: it returns a new, re-validated MockDataset and never touches the original.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from mock_dataset import (
    SUPPORTED_RECURRENCE,
    AddEventChange,
    AddMessageChange,
    CancelEventChange,
    DatasetEvent,
    DatasetEventTime,
    MockDataset,
    RescheduleEventChange,
)
from mock_state import instance_id, shift_event_time

WEEK = timedelta(days=7)


def whole_weeks_since(seeded_at: datetime, now: datetime) -> int:
    """How many whole weeks lie between the dataset's anchor and now (floor; 0 if the anchor is in the future).

    Floor, not round: the shifted anchor must stay at or before now, so nothing in the shifted history lies in the
    future (a message "sent tomorrow" would look broken in the dashboard).
    """
    return max(0, (now - seeded_at) // WEEK)


def shift_dataset(dataset: MockDataset, weeks: int) -> MockDataset:
    """The dataset moved `weeks` whole weeks later (see the module docstring). weeks == 0 returns it unchanged."""
    if weeks == 0:
        return dataset
    step = WEEK * weeks
    renamed = _shifted_occurrence_ids(dataset, step)

    def event(source: DatasetEvent) -> dict[str, Any]:
        data = source.model_dump()
        data["start"] = shift_event_time(source.start, step).model_dump()
        data["end"] = shift_event_time(source.end, step).model_dump()
        for field in ("booked_at", "cancelled_at"):
            if data[field] is not None:
                data[field] = data[field] + step
        return data

    def change(source: Any) -> dict[str, Any]:
        data = source.model_dump()
        if isinstance(source, AddMessageChange):
            data["message"]["sent_at"] = source.message.sent_at + step
        elif isinstance(source, AddEventChange):
            data["event"] = event(source.event)
        elif isinstance(source, RescheduleEventChange):
            data["event_id"] = renamed.get(source.event_id, source.event_id)
            data["start"] = shift_event_time(source.start, step).model_dump()
            data["end"] = shift_event_time(source.end, step).model_dump()
        elif isinstance(source, CancelEventChange):
            data["event_id"] = renamed.get(source.event_id, source.event_id)
        return data

    data = dataset.model_dump()
    data["seeded_at"] = dataset.seeded_at + step
    data["mailbox"]["messages"] = [
        dict(message.model_dump(), sent_at=message.sent_at + step) for message in dataset.mailbox.messages
    ]
    data["calendar"]["events"] = [event(source) for source in dataset.calendar.events]
    data["scripted_changes"] = [change(source) for source in dataset.scripted_changes]
    # Re-validate: the shifted dataset passes the same checks as one written by hand.
    return MockDataset.model_validate(data)


def _shifted_occurrence_ids(dataset: MockDataset, step: timedelta) -> dict[str, str]:
    """Old occurrence ID -> new occurrence ID, for every series in the seed or added by a scripted change.

    An occurrence ID is <series id>_<start in UTC>. The new one is computed from the shifted LOCAL start, not by adding
    whole weeks to the UTC part, because a series in a daylight-saving zone can land on a different UTC hour.
    """
    series = [e for e in dataset.calendar.events if e.recurrence]
    series += [c.event for c in dataset.scripted_changes if isinstance(c, AddEventChange) and c.event.recurrence]
    renamed: dict[str, str] = {}
    for source in series:
        for start in _occurrence_starts(source):
            renamed[instance_id(source.id, start)] = instance_id(source.id, shift_event_time(start, step))
    return renamed


def _occurrence_starts(event: DatasetEvent) -> list[DatasetEventTime]:
    """The start of every occurrence of a series, expanded the way the mock stores them."""
    match = SUPPORTED_RECURRENCE.match(event.recurrence or "")
    assert match is not None  # only called for validated series
    every = timedelta(days=1 if match.group(1) == "DAILY" else 7)
    return [shift_event_time(event.start, every * n) for n in range(int(match.group(2)))]
