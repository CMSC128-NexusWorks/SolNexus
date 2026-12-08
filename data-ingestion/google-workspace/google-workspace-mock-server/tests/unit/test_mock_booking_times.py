"""Booking and cancel times on seeded events: each booking is created when it was booked, not at the seed time."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from mock_dataset import MockDataset
from mock_settings import DATASETS_DIR
from mock_state import MockGoogleState

FROZEN_NOW = datetime(2026, 11, 25, 3, 0, tzinfo=UTC)


def with_booking_times(**times: str) -> MockDataset:
    """The shipped dataset with booking/cancel times on the Reyes demo booking."""
    data = json.loads((DATASETS_DIR / "synthetic_soltech.json").read_text(encoding="utf-8"))
    event = next(e for e in data["calendar"]["events"] if e["id"] == "evt-calendly-reyes-demo")
    event.update(times)
    return MockDataset.model_validate(data)


def test_a_booking_is_created_at_its_booked_at_not_at_the_seed_time():
    dataset = with_booking_times(booked_at="2026-11-10T21:05:00+08:00")

    resource = MockGoogleState(dataset, clock=lambda: FROZEN_NOW).calendar.events["evt-calendly-reyes-demo"].resource

    # Gold times "demo booked" from `created`; the seed time would put every booking on one day.
    assert resource["created"] == resource["updated"] == "2026-11-10T13:05:00.000Z"


def test_a_cancelled_booking_gets_a_second_cancelled_version_at_cancelled_at():
    dataset = with_booking_times(booked_at="2026-11-10T21:05:00+08:00", cancelled_at="2026-11-12T09:00:00+08:00")

    stored = MockGoogleState(dataset, clock=lambda: FROZEN_NOW).calendar.events["evt-calendly-reyes-demo"]

    assert stored.resource["status"] == "cancelled"
    assert stored.resource["created"] == "2026-11-10T13:05:00.000Z"
    assert stored.resource["updated"] == "2026-11-12T01:00:00.000Z"


def test_seeded_writes_are_numbered_in_time_order():
    # Change numbers (etags, sync positions) must grow with `updated`, as in Google, whatever the file order.
    dataset = with_booking_times(booked_at="2026-11-01T08:00:00+08:00")
    state = MockGoogleState(dataset, clock=lambda: FROZEN_NOW)

    by_change = sorted(state.calendar.events.values(), key=lambda stored: stored.change_number)

    updated = [stored.resource["updated"] for stored in by_change]
    assert updated == sorted(updated)
    assert by_change[0].resource["id"] == "evt-calendly-reyes-demo"


@pytest.mark.parametrize(
    ("times", "expected"),
    [
        ({"booked_at": "2026-11-10T21:05:00"}, "needs a UTC offset"),
        (
            {"booked_at": "2026-11-12T09:00:00+08:00", "cancelled_at": "2026-11-10T09:00:00+08:00"},
            "must not be before",
        ),
    ],
)
def test_booking_times_are_validated(times, expected):
    with pytest.raises(ValueError, match=expected):
        with_booking_times(**times)


def test_a_whole_series_cannot_be_cancelled_with_cancelled_at():
    data = json.loads((DATASETS_DIR / "synthetic_soltech.json").read_text(encoding="utf-8"))
    series = next(e for e in data["calendar"]["events"] if e.get("recurrence"))
    series["cancelled_at"] = "2026-11-12T09:00:00+08:00"

    with pytest.raises(ValueError, match="for single events"):
        MockDataset.model_validate(data)
