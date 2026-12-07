"""The whole-week shift that moves a demo dataset to the current week, and the MOCK_TIME_SHIFT setting."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from mock_app import load_mock_google_state_or_exit
from mock_dataset import MockDataset, read_dataset_or_problems
from mock_settings import DATASETS_DIR, MockServerSettings, collect_settings_or_errors
from mock_state import find_unplayable_dataset_parts
from mock_time_shift import shift_dataset, whole_weeks_since


def shipped() -> MockDataset:
    dataset, _ = read_dataset_or_problems(DATASETS_DIR / "synthetic_soltech.json")
    assert dataset is not None
    return dataset


# --- whole-week shift ---


@pytest.mark.parametrize(
    ("now", "weeks"),
    [
        (datetime(2026, 11, 20, tzinfo=UTC), 0),
        (datetime(2026, 11, 26, 23, 59, tzinfo=UTC), 0),
        (datetime(2026, 11, 27, tzinfo=UTC), 1),
        (datetime(2027, 3, 1, tzinfo=UTC), 14),
        (datetime(2026, 1, 1, tzinfo=UTC), 0),  # an anchor in the future is never shifted backwards
    ],
)
def test_whole_weeks_since_rounds_down_so_nothing_lands_in_the_future(now, weeks):
    assert whole_weeks_since(datetime(2026, 11, 20, tzinfo=UTC), now) == weeks


def test_no_shift_returns_the_dataset_unchanged():
    dataset = shipped()

    assert shift_dataset(dataset, 0) is dataset


def test_shift_keeps_every_weekday_and_local_clock_time():
    dataset = shipped()

    shifted = shift_dataset(dataset, 3)

    assert shifted.seeded_at == dataset.seeded_at + timedelta(weeks=3)
    for before, after in zip(dataset.mailbox.messages, shifted.mailbox.messages, strict=True):
        assert after.sent_at - before.sent_at == timedelta(weeks=3)
        assert (after.sent_at.weekday(), after.sent_at.time()) == (before.sent_at.weekday(), before.sent_at.time())
    for before, after in zip(dataset.calendar.events, shifted.calendar.events, strict=True):
        if before.start.date_time is not None:
            assert after.start.date_time - before.start.date_time == timedelta(weeks=3)
            assert after.start.time_zone == before.start.time_zone
        else:
            assert after.start.date - before.start.date == timedelta(weeks=3)


def test_shift_keeps_local_time_for_a_series_across_daylight_saving():
    # The Los Angeles series stays at 17:00 local; its UTC hour may differ after the shift, so IDs are recomputed.
    shifted = shift_dataset(shipped(), 20)
    series = next(e for e in shifted.calendar.events if e.id == "evt-villanueva-weekly-dst")

    local = series.start.date_time.replace(tzinfo=ZoneInfo(series.start.time_zone))
    assert (local.hour, local.minute) == (17, 0)


def test_shift_renames_occurrence_ids_in_scripted_changes_so_they_still_apply():
    dataset = shipped()

    shifted = shift_dataset(dataset, 5)

    cancel = shifted.scripted_changes[4]
    assert cancel.event_id == "evt-northpoint-golive-weekly_20270120T060000Z"
    assert find_unplayable_dataset_parts(shifted, "shifted.json") == []


def test_shifted_scripted_mail_and_bookings_move_too():
    dataset = shipped()

    shifted = shift_dataset(dataset, 2)

    assert shifted.scripted_changes[0].message.sent_at == dataset.scripted_changes[0].message.sent_at + timedelta(
        weeks=2
    )
    added_before, added_after = dataset.scripted_changes[5].event, shifted.scripted_changes[5].event
    assert added_after.start.date_time - added_before.start.date_time == timedelta(weeks=2)


# --- MOCK_TIME_SHIFT ---


def test_time_shift_defaults_to_none_and_rejects_unknown_values():
    settings, _ = collect_settings_or_errors({})
    assert settings is not None and settings.time_shift == "none"

    settings, problems = collect_settings_or_errors({"MOCK_TIME_SHIFT": "days"})

    assert settings is None
    assert [p.variable for p in problems] == ["MOCK_TIME_SHIFT"]


def test_whole_weeks_moves_the_dataset_to_the_current_week_and_runs_on_the_real_clock():
    now = datetime(2027, 3, 3, 10, 30, tzinfo=UTC)  # 14 weeks and 5 days after the shipped anchor
    settings = MockServerSettings(
        environment="ci", log_level="INFO", dataset_name="synthetic_soltech", time_shift="whole_weeks"
    )

    state = load_mock_google_state_or_exit(settings, now=lambda: now)

    assert state.dataset.seeded_at == datetime(2026, 11, 20, tzinfo=UTC) + timedelta(weeks=14)
    assert now - timedelta(days=7) < state.dataset.seeded_at <= now
    assert abs((state.clock() - now).total_seconds()) < 60
