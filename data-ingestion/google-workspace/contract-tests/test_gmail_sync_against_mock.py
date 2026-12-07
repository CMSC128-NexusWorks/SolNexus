"""Contract: the master's real Gmail client and sync (services.gmail_client, services.gmail_sync) against the mock.

What runs for real here: google-auth refreshing an access token from a token file, requests over HTTP, Gmail paging
and history, base64url and RFC 822 parsing, error classification and retries, and the bronze writes in Postgres.
Only Google is replaced, by the mock container, and the mock is driven through its /_mock controls.

Dataset facts these tests rely on (datasets/README.md in the mock): 16 messages; messages.list hides the spam one, so
a full sync lists 15. Gmail selection (SNX-77, docs/contracts/gmail-selection-v1.md) includes 9 of them and skips 6:
the draft (rule 0) and one message for each noise rule. Every test syncs with the same settings (conftest's
GMAIL_SETTINGS), so the database only ever holds what those settings select.

Bronze and the skip table are append-only and shared with earlier runs and the calendar tests, so assertions check
what a sync did, or rows keyed to this run (its job_run_id, new message IDs), never absolute totals. A database that
stored the seed before selection existed still holds its noise in bronze, and selection never decides a stored
message again: recreate the throwaway test database once (data-platform/README.md, Tests).
"""

from __future__ import annotations

import uuid
from collections import Counter

import pytest
from conftest import GMAIL_SETTINGS, MOCK_MAILBOX
from services import gmail_selection, gmail_sync
from services.checkpoints import load_checkpoint
from services.gmail_client import GmailClient
from services.gmail_sync import sync_mailbox
from services.google_api import GoogleAuthError, GoogleQuotaExhausted, RetryPolicy

# The master's backfill query is measured by the mock from its own clock, which starts at the dataset's seed time,
# so every seeded message is inside the window whenever the tests run.
SETTINGS = GMAIL_SETTINGS
# A first contact is an external_contact, or a known_participant when the calendar tests already opened an inquiry
# for the same person's booking: both are right, and which one depends on test order.
FIRST_CONTACT = frozenset({"external_contact", "known_participant"})
INCLUDED_SEED = {
    "msg-001": FIRST_CONTACT,  # Reyes's first email
    "msg-002": {"known_thread"},  # SolTech's reply in her thread
    "msg-003": FIRST_CONTACT,  # Northpoint
    "msg-008": FIRST_CONTACT,  # Peña
    "msg-009": {"known_thread"},  # Reyes again, same thread
    "msg-010": FIRST_CONTACT,  # Villanueva
    "msg-015": {"known_thread"},  # Reyes's out-of-office auto-reply: automated, but in a known thread
    "msg-016": {"include_label"},  # an automated referral staff labelled
    "msg-017": {"external_contact"},  # SolTech's outreach to a clinic nobody knows yet
}
SKIPPED_SEED = {
    "msg-004": "automated",  # newsletter with list headers
    "msg-005": "not_exchanged_mail",  # draft
    "msg-007": "internal_only",  # SolTech onboarding to SolTech sales
    "msg-012": "automated",  # Calendly's booking notification (the calendar carries the booking)
    "msg-013": "excluded_sender",  # hosting invoice from an excluded vendor
    "msg-014": "gmail_category",  # Promotions, from a person, no list headers
}
STORED_SEED_COUNT = len(INCLUDED_SEED)


@pytest.fixture
def sleeps() -> list[float]:
    """Backoff waits the client asked for. Recorded instead of slept, so retry tests run in milliseconds."""
    return []


@pytest.fixture
def gmail(token_file, mock_url, mock_token_uri, sleeps) -> GmailClient:
    """The production client, built from a token file exactly as the ingest DAG builds it. Only its two addresses
    differ from production: where tokens are refreshed and where Gmail lives, both the mock's."""
    return GmailClient.from_token_file(
        token_file,
        token_uri=mock_token_uri,
        api_root=f"{mock_url}/gmail/v1/users/me",
        retry_policy=RetryPolicy(max_retries=3),
        sleep=sleeps.append,
    )


def query(db, sql: str, *params) -> list[tuple]:
    with db.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    db.commit()
    return rows


def skip_rules(db, rules_version: str = gmail_selection.RULES_VERSION) -> dict[str, str]:
    """message ID -> skipping rule, for every skip recorded for the mock mailbox under this rules version."""
    rows = query(
        db,
        """
        SELECT source_message_id, rule_code FROM app.message_selection_skips
        WHERE source_account_id = %s AND rules_version = %s
        """,
        MOCK_MAILBOX,
        rules_version,
    )
    return dict(rows)


def stored_message_ids(db) -> set[str]:
    with db.cursor() as cur:
        cur.execute(
            "SELECT source_message_id FROM bronze.raw_messages"
            " WHERE source_channel = 'gmail' AND source_account_id = %s",
            (MOCK_MAILBOX,),
        )
        rows = {row[0] for row in cur.fetchall()}
    db.commit()
    return rows


def new_message(**fields) -> dict:
    """A message in the mock's dataset schema, with an ID and thread no earlier run used. fields override the
    defaults (an inbound first contact from a new clinic)."""
    tag = uuid.uuid4().hex[:8]
    return {
        "id": f"msg-contract-{tag}",
        "thread_id": f"thr-contract-{tag}",
        "labels": ["INBOX"],
        "sent_at": "2026-11-20T09:30:00+08:00",
        "sender": f"Clinic {tag} <owner-{tag}@contract-clinic.example.test>",
        "to": ["sales@soltech.example.test"],
        "subject": "Demo request",
        "body": "Good morning, may we book a demo of your YAKAP EMR?",
        **fields,
    }


# --- full sync of the seed ---


def test_full_sync_stores_only_selected_messages_and_saves_the_cursor(gmail, db, job_run_id):
    summary = sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)

    assert summary["mode"] == "full"
    # Fresh database: all inserted. Re-run: all already stored. Either way, every one is accounted for once.
    assert summary["inserted"] + summary["already_stored"] == STORED_SEED_COUNT
    stored = stored_message_ids(db)
    assert set(INCLUDED_SEED) <= stored
    assert not set(SKIPPED_SEED) & stored  # skipped mail never reaches bronze
    # Skipped messages are not in bronze, so every run decides them again and counts them the same way.
    assert summary["skipped_by_label"] == 1
    skipped = {key: value for key, value in summary.items() if key.startswith("skipped_") and key != "skipped_by_label"}
    expected = Counter(f"skipped_{rule}" for rule in SKIPPED_SEED.values() if rule != "not_exchanged_mail")
    assert {key: value for key, value in skipped.items() if value} == dict(expected)
    assert load_checkpoint(db, "gmail", MOCK_MAILBOX) == gmail.get_profile()["historyId"]


def test_each_seed_message_gets_the_contracts_rule(gmail, db, job_run_id):
    sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)

    rows = query(
        db,
        """
        SELECT source_message_id, parsed_payload -> 'selection' FROM bronze.raw_messages
        WHERE source_account_id = %s AND source_message_id = ANY(%s)
        """,
        MOCK_MAILBOX,
        list(INCLUDED_SEED),
    )
    for message_id, selection in rows:
        assert selection["rule"] in INCLUDED_SEED[message_id], message_id
        assert selection["rules_version"] == "v1"
    assert {mid: rule for mid, rule in skip_rules(db).items() if mid in SKIPPED_SEED} == SKIPPED_SEED


def test_a_replayed_sync_decides_skipped_mail_again_but_records_nothing_new(gmail, db, job_run_id, mock_control):
    sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)
    mock_control("gmail/expire-history")
    replay_run = f"{job_run_id}-replay"

    replay = sync_mailbox(gmail, db, SETTINGS, job_run_id=replay_run)

    assert replay["mode"] == "full_resync" and replay["inserted"] == 0
    assert replay["skipped_automated"] == 2  # decided again ...
    recorded_by_replay = query(db, "SELECT count(*) FROM app.message_selection_skips WHERE job_run_id = %s", replay_run)
    assert recorded_by_replay == [(0,)]  # ... but already recorded under this rules version


def test_a_new_rules_version_records_its_own_skip_decisions(gmail, db, job_run_id, monkeypatch):
    # The contract's procedure: release a new version, clear the cursor (the db fixture did), run a full sync.
    new_version = f"contract-{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(gmail_selection, "RULES_VERSION", new_version)
    monkeypatch.setattr(gmail_sync, "RULES_VERSION", new_version)

    summary = sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)

    assert summary["already_stored"] + summary["inserted"] == STORED_SEED_COUNT  # included mail stays in bronze
    assert skip_rules(db, new_version) == SKIPPED_SEED


# --- incremental selection over the real wire format ---


def test_new_automated_mail_from_a_stranger_is_skipped_and_opens_no_inquiry(gmail, db, job_run_id, mock_control):
    sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)
    tag = uuid.uuid4().hex[:8]
    sender = f"digest-{tag}@news-contract.example.test"
    digest = new_message(sender=f"Digest <{sender}>", headers={"List-Unsubscribe": f"<mailto:{sender}>"})
    mock_control("gmail/messages", digest)

    summary = sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)

    assert (summary["mode"], summary["skipped_automated"], summary["inserted"]) == ("incremental", 1, 0)
    assert digest["id"] not in stored_message_ids(db)
    assert skip_rules(db)[digest["id"]] == "automated"
    inquiries = query(db, "SELECT count(*) FROM app.lead_inquiries WHERE external_participant_id = %s", sender)
    assert inquiries == [(0,)]


def test_a_known_clinic_writing_under_updates_is_still_included(gmail, db, job_run_id, mock_control):
    # Reyes is known after the first sync (her inquiry, or her booking's). A new thread, Gmail's Updates tab and a
    # list header would each skip a stranger's message; rule 2 comes first.
    sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)
    update = new_message(
        sender="Dr. Ana Reyes <ana.reyes@reyesfamilyclinic.example.test>",
        labels=["INBOX", "CATEGORY_UPDATES"],
        headers={"List-Id": "Reyes Clinic Notices <notices.reyesfamilyclinic.example.test>"},
        subject="Clinic schedule update",
    )
    mock_control("gmail/messages", update)

    summary = sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)

    assert (summary["included_known_participant"], summary["inserted"]) == (1, 1)
    assert update["id"] in stored_message_ids(db)


# --- the rest of the sync, unchanged by selection ---


def test_parsed_direction_and_participant_come_through_the_real_wire_format(gmail, db, job_run_id):
    sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)

    with db.cursor() as cur:
        cur.execute(
            """
            SELECT source_message_id, direction, external_participant_id FROM bronze.raw_messages
            WHERE source_account_id = %s AND source_message_id IN ('msg-002', 'msg-008')
            """,
            (MOCK_MAILBOX,),
        )
        rows = {row[0]: row[1:] for row in cur.fetchall()}
    db.commit()

    assert rows["msg-002"] == ("outbound", "ana.reyes@reyesfamilyclinic.example.test")
    # Non-ASCII display name, RFC 2047-encoded by the mock and decoded by the master's parser.
    assert rows["msg-008"] == ("inbound", "jose.pena@penapediatrics.example.test")


def test_incremental_sync_picks_up_only_new_mail(gmail, db, job_run_id, mock_control):
    sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)
    arrived = new_message()
    mock_control("gmail/messages", arrived)

    summary = sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)

    assert summary["mode"] == "incremental"
    assert summary["inserted"] == 1 and summary["already_stored"] == 0
    assert summary["included_external_contact"] == 1
    assert arrived["id"] in stored_message_ids(db)
    assert load_checkpoint(db, "gmail", MOCK_MAILBOX) == gmail.get_profile()["historyId"]


def test_history_gap_falls_back_to_a_full_resync_without_duplicates(gmail, db, job_run_id, mock_control):
    sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)
    mock_control("gmail/expire-history")

    summary = sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)
    next_run = sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)

    assert summary["mode"] == "full_resync"
    assert summary["inserted"] == 0 and summary["already_stored"] == STORED_SEED_COUNT  # recognized, not stored twice
    # The cursor the resync saved is valid, so the following run is incremental again (not another resync).
    assert next_run["mode"] == "incremental"


def test_throttling_is_ridden_out_by_backoff(gmail, db, job_run_id, mock_control, sleeps):
    mock_control("faults", {"target": "gmail", "kind": "rate_limit", "times": 2, "retry_after_seconds": 2})

    summary = sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)

    assert summary["mode"] == "full"
    assert len(sleeps) == 2 and all(wait >= 2 for wait in sleeps)  # Retry-After honoured


def test_used_up_daily_quota_stops_the_run_and_leaves_no_cursor(gmail, db, job_run_id, mock_control):
    mock_control("faults", {"target": "gmail", "kind": "daily_quota", "times": 1})

    with pytest.raises(GoogleQuotaExhausted):
        sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)

    assert load_checkpoint(db, "gmail", MOCK_MAILBOX) is None  # next run starts from the same place


def test_expired_access_token_is_refreshed_transparently_mid_run(gmail, db, job_run_id, mock_control):
    sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)  # the client now holds an access token
    mock_control("oauth/expire-access-tokens")
    mock_control("gmail/messages", new_message())

    summary = sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)

    assert summary["mode"] == "incremental" and summary["inserted"] == 1


def test_revoked_consent_is_an_auth_error_that_needs_a_person(
    token_file, mock_url, mock_token_uri, db, job_run_id, mock_control
):
    mock_control("oauth/revoke")
    gmail = GmailClient.from_token_file(token_file, token_uri=mock_token_uri, api_root=f"{mock_url}/gmail/v1/users/me")

    with pytest.raises(GoogleAuthError):
        sync_mailbox(gmail, db, SETTINGS, job_run_id=job_run_id)

    assert load_checkpoint(db, "gmail", MOCK_MAILBOX) is None
