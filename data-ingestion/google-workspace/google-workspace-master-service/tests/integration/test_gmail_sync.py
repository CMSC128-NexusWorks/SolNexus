"""Postgres-backed tests for the sync loop, using an in-memory fake Gmail mailbox.

The fake lists messages newest first, as Gmail does; the selection tests (SNX-77) at the end rely on that.
"""

from __future__ import annotations

import pytest

from services.checkpoints import load_checkpoint
from services.gmail_sync import SyncSettings, sync_mailbox
from services.google_api import GoogleRetriesExhausted
from tests.fake_gmail import FakeMailbox
from tests.gmail_messages import api_message, inbound, outbound, rfc822

RUN = "test-run"


def stored_ids(db, mailbox):
    with db.cursor() as cur:
        cur.execute(
            "SELECT source_message_id FROM bronze.raw_messages WHERE source_account_id = %s ORDER BY 1",
            (mailbox,),
        )
        rows = [r[0] for r in cur.fetchall()]
    db.commit()
    return rows


@pytest.fixture
def mailbox(parties):
    box = FakeMailbox(parties.mailbox)
    box.add(inbound("m1", sender=parties.lead, mailbox=parties.mailbox))
    box.add(outbound("m2", to=parties.lead, mailbox=parties.mailbox))
    box.add(inbound("m3", sender=parties.lead, mailbox=parties.mailbox))
    return box


def test_first_run_is_a_full_sync_that_saves_the_starting_history_id(db, parties, mailbox):
    summary = sync_mailbox(mailbox, db, SyncSettings(backfill_query="newer_than:30d"), RUN)

    assert summary["mode"] == "full"
    assert summary["inserted"] == 3 and summary["pages"] == 2
    assert stored_ids(db, parties.mailbox) == ["m1", "m2", "m3"]
    assert load_checkpoint(db, "gmail", parties.mailbox) == "103"
    assert mailbox.queries[0] == ("list", "newer_than:30d", None)


def test_next_run_reads_only_new_history(db, parties, mailbox):
    sync_mailbox(mailbox, db, SyncSettings(), RUN)
    mailbox.add(inbound("m4", sender=parties.lead, mailbox=parties.mailbox))

    summary = sync_mailbox(mailbox, db, SyncSettings(), RUN)

    assert summary["mode"] == "incremental"
    assert (summary["inserted"], summary["duplicate"]) == (1, 0)
    assert mailbox.queries[-1] == ("history", "103", None)
    assert load_checkpoint(db, "gmail", parties.mailbox) == "104"


def test_rerun_with_nothing_new_changes_nothing(db, parties, mailbox):
    sync_mailbox(mailbox, db, SyncSettings(), RUN)

    summary = sync_mailbox(mailbox, db, SyncSettings(), RUN)

    assert summary["mode"] == "incremental"
    assert {k: v for k, v in summary.items() if k != "mode" and v} == {"pages": 1}
    assert stored_ids(db, parties.mailbox) == ["m1", "m2", "m3"]


def test_failure_mid_run_keeps_committed_pages_and_old_checkpoint(db, parties, mailbox):
    # Oldest first: page one is [m1], page two [m2, m3]; downloading m3 fails after page one committed.
    mailbox.fail_on_fetch = "m3"

    with pytest.raises(GoogleRetriesExhausted):
        sync_mailbox(mailbox, db, SyncSettings(), RUN)

    assert stored_ids(db, parties.mailbox) == ["m1"]
    assert load_checkpoint(db, "gmail", parties.mailbox) is None  # the uncommitted page is not skipped

    mailbox.fail_on_fetch = None
    summary = sync_mailbox(mailbox, db, SyncSettings(), RUN)

    assert stored_ids(db, parties.mailbox) == ["m1", "m2", "m3"]
    assert (summary["inserted"], summary["already_stored"]) == (2, 1)
    assert mailbox.fetched[-2:] == ["m2", "m3"]  # the committed message was not downloaded again
    assert load_checkpoint(db, "gmail", parties.mailbox) == "103"


def test_a_full_sync_lists_every_page_before_storing_anything(db, parties, mailbox):
    # The price of deciding oldest first: a listing failure stores nothing, and the next run lists again.
    mailbox.fail_on_list_call = 2

    with pytest.raises(GoogleRetriesExhausted):
        sync_mailbox(mailbox, db, SyncSettings(), RUN)

    assert stored_ids(db, parties.mailbox) == [] and mailbox.fetched == []


def test_expired_cursor_falls_back_to_full_resync_without_duplicates(db, parties, mailbox):
    sync_mailbox(mailbox, db, SyncSettings(), RUN)
    mailbox.add(inbound("m4", sender=parties.lead, mailbox=parties.mailbox))
    mailbox.history_expired = True

    summary = sync_mailbox(mailbox, db, SyncSettings(), RUN)

    assert summary["mode"] == "full_resync"
    assert (summary["inserted"], summary["already_stored"], summary["duplicate"]) == (1, 3, 0)
    assert mailbox.fetched[-1:] == ["m4"]  # the resync downloaded only the new message
    assert load_checkpoint(db, "gmail", parties.mailbox) == "104"


def test_drafts_and_deleted_messages_are_counted_not_stored(db, parties, mailbox):
    mailbox.add(api_message("draft", rfc822(sender=parties.mailbox, to=parties.lead), labels=("DRAFT",)))

    summary = sync_mailbox(mailbox, db, SyncSettings(), RUN)
    mailbox.added_since[mailbox.history_id] = ["gone"]  # in the history, then deleted before its metadata is read
    mailbox.history_id += 1
    summary2 = sync_mailbox(mailbox, db, SyncSettings(), RUN)

    assert summary["skipped_by_label"] == 1
    assert "draft" not in stored_ids(db, parties.mailbox) and "draft" not in mailbox.fetched
    assert skips(db, parties.mailbox) == [("draft", "not_exchanged_mail")]
    assert (summary2["mode"], summary2["deleted_before_fetch"]) == ("incremental", 1)


def test_label_filter_is_passed_to_both_listing_calls(db, parties, mailbox):
    settings = SyncSettings(label_id="Label_SolNexus")

    sync_mailbox(mailbox, db, settings, RUN)
    sync_mailbox(mailbox, db, settings, RUN)

    assert mailbox.queries[0] == ("list", None, "Label_SolNexus")
    assert mailbox.queries[-1] == ("history", "103", "Label_SolNexus")


def test_summary_contains_no_addresses(db, parties, mailbox):
    summary = sync_mailbox(mailbox, db, SyncSettings(), RUN)

    assert "example.test" not in repr(summary)


def test_unparseable_message_is_quarantined_and_cursor_moves_on(db, parties, mailbox):
    # Selected from their metadata (a new external contact), then their full download cannot be parsed.
    headers = {"From": parties.lead, "To": parties.mailbox}
    broken = {"threadId": "t", "labelIds": ["INBOX"], "metadata_headers": headers}
    mailbox.add({"id": "broken-base64", "raw": "!!not base64!!", **broken})
    mailbox.add({"id": "no-raw-field", **broken})

    first = sync_mailbox(mailbox, db, SyncSettings(), RUN)
    second = sync_mailbox(mailbox, db, SyncSettings(), RUN)

    assert (first["quarantined"], first["inserted"]) == (2, 3)
    assert load_checkpoint(db, "gmail", parties.mailbox) == "105"  # not stuck behind the bad messages
    assert second["mode"] == "incremental" and second["quarantined"] == 0
    with db.cursor() as cur:
        cur.execute(
            "SELECT source_message_id, reason FROM bronze.quarantined_messages WHERE source_account_id = %s ORDER BY 1",
            (parties.mailbox,),
        )
        rows = cur.fetchall()
    db.commit()
    assert rows[0][0] == "broken-base64" and rows[0][1].startswith("parse_error:")
    assert rows[1] == ("no-raw-field", "parse_error:KeyError")


# --- selection (SNX-77, docs/contracts/gmail-selection-v1.md) ---

INTERNAL = frozenset({"soltech.example.test"})
SELECTING = SyncSettings(internal_domains=INTERNAL, excluded_senders=frozenset({"vendor.example.test"}))


def skips(db, mailbox) -> list[tuple[str, str]]:
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT source_message_id, rule_code FROM app.message_selection_skips
            WHERE source_account_id = %s ORDER BY 1
            """,
            (mailbox,),
        )
        rows = cur.fetchall()
    db.commit()
    return rows


def selection_of(db, mailbox, message_id) -> dict:
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT parsed_payload -> 'selection' FROM bronze.raw_messages
            WHERE source_account_id = %s AND source_message_id = %s
            """,
            (mailbox, message_id),
        )
        (selection,) = cur.fetchone()
    db.commit()
    return selection


def noise(parties) -> list[dict]:
    """One message for each skipping rule after rule 0, each in its own thread."""
    return [
        api_message(
            "newsletter",
            rfc822(sender="news@clinicops.example.test", to=parties.mailbox, headers={"List-Unsubscribe": "<u>"}),
            thread_id="thr-news",
        ),
        api_message("staff", rfc822(sender="ops@soltech.example.test", to=parties.mailbox), thread_id="thr-staff"),
        api_message(
            "promo",
            rfc822(sender="invites@expo.example.test", to=parties.mailbox),
            labels=("INBOX", "CATEGORY_PROMOTIONS"),
            thread_id="thr-promo",
        ),
        api_message("invoice", rfc822(sender="billing@vendor.example.test", to=parties.mailbox), thread_id="thr-inv"),
    ]


def test_skipped_mail_is_never_downloaded_or_stored_and_leaves_a_content_free_record(db, parties, mailbox):
    for message in noise(parties):
        mailbox.add(message)

    summary = sync_mailbox(mailbox, db, SELECTING, RUN)

    assert stored_ids(db, parties.mailbox) == ["m1", "m2", "m3"]
    assert set(mailbox.fetched) == {"m1", "m2", "m3"}  # only included mail is downloaded in full
    assert set(mailbox.metadata_fetched) == {"m1", "m2", "m3", "newsletter", "staff", "promo", "invoice"}
    assert skips(db, parties.mailbox) == [
        ("invoice", "excluded_sender"),
        ("newsletter", "automated"),
        ("promo", "gmail_category"),
        ("staff", "internal_only"),
    ]
    selection_counts = {k: v for k, v in summary.items() if k.startswith(("included_", "skipped_")) and v}
    assert selection_counts == {
        "included_external_contact": 1,
        "included_known_thread": 2,
        "skipped_automated": 1,
        "skipped_internal_only": 1,
        "skipped_gmail_category": 1,
        "skipped_excluded_sender": 1,
    }


def test_an_included_message_records_its_rule_and_rules_version(db, parties, mailbox):
    sync_mailbox(mailbox, db, SELECTING, RUN)

    assert selection_of(db, parties.mailbox, "m1") == {"rule": "external_contact", "rules_version": "v1"}
    assert selection_of(db, parties.mailbox, "m3") == {"rule": "known_thread", "rules_version": "v1"}


def test_a_replay_decides_skipped_mail_again_but_records_it_once(db, parties, mailbox):
    for message in noise(parties):
        mailbox.add(message)
    sync_mailbox(mailbox, db, SELECTING, RUN)
    mailbox.history_expired = True

    resync = sync_mailbox(mailbox, db, SELECTING, RUN)

    assert resync["mode"] == "full_resync" and resync["skipped_automated"] == 1
    assert len(skips(db, parties.mailbox)) == 4


def test_a_reply_listed_before_its_thread_is_decided_after_it(db, parties):
    # Gmail lists the auto-reply first (newest first); deciding oldest first sees the clinic's email include the
    # thread before the auto-reply is decided, across a page boundary (page size 2).
    box = FakeMailbox(parties.mailbox)
    box.add(inbound("first", sender=parties.lead, mailbox=parties.mailbox, thread_id="thr-clinic"))
    box.add(outbound("answer", to=parties.lead, mailbox=parties.mailbox, thread_id="thr-clinic"))
    auto_reply = rfc822(sender=parties.lead, to=parties.mailbox, headers={"Auto-Submitted": "auto-replied"})
    box.add(api_message("auto-reply", auto_reply, thread_id="thr-clinic"))

    summary = sync_mailbox(box, db, SELECTING, RUN)

    assert stored_ids(db, parties.mailbox) == ["answer", "auto-reply", "first"]
    assert (summary["included_external_contact"], summary["included_known_thread"]) == (1, 2)


def test_an_auto_reply_in_a_thread_stored_by_an_earlier_run_is_included(db, parties, mailbox):
    sync_mailbox(mailbox, db, SELECTING, RUN)
    auto_reply = rfc822(sender=parties.lead, to=parties.mailbox, headers={"Auto-Submitted": "auto-replied"})
    mailbox.add(api_message("auto-reply", auto_reply, thread_id="thread-1"))

    summary = sync_mailbox(mailbox, db, SELECTING, RUN)

    assert (summary["mode"], summary["included_known_thread"]) == ("incremental", 1)
    assert selection_of(db, parties.mailbox, "auto-reply")["rule"] == "known_thread"


def test_a_known_person_is_included_in_a_new_thread_under_updates(db, parties, mailbox):
    sync_mailbox(mailbox, db, SELECTING, RUN)  # the lead's first email opens an inquiry: a known person
    update = rfc822(sender=parties.lead, to=parties.mailbox, headers={"List-Id": "<clinic.example.test>"})
    mailbox.add(api_message("update", update, labels=("INBOX", "CATEGORY_UPDATES"), thread_id="thr-new"))

    summary = sync_mailbox(mailbox, db, SELECTING, RUN)

    assert summary["included_known_participant"] == 1
    assert "update" in stored_ids(db, parties.mailbox)


def test_the_staff_include_label_includes_automated_mail(db, parties, mailbox):
    labelled = rfc822(sender="no-reply@network.example.test", to=parties.mailbox)
    mailbox.add(api_message("labelled", labelled, labels=("INBOX", "Label_Include"), thread_id="thr-label"))

    summary = sync_mailbox(mailbox, db, SyncSettings(internal_domains=INTERNAL, include_label_id="Label_Include"), RUN)

    assert summary["included_include_label"] == 1
    assert selection_of(db, parties.mailbox, "labelled")["rule"] == "include_label"


def test_label_only_mode_includes_every_listed_message_except_not_exchanged_mail(db, parties, mailbox):
    for message in noise(parties):
        mailbox.add(message)

    summary = sync_mailbox(mailbox, db, SyncSettings(label_id="Label_SolNexus", internal_domains=INTERNAL), RUN)

    # The fake ignores the label filter, so every message is "listed": all 7 are included as label_only.
    assert summary["included_label_only"] == 7 and summary["skipped_automated"] == 0
    assert skips(db, parties.mailbox) == []


def test_the_mailbox_itself_is_internal_even_without_internal_domains(db, parties):
    box = FakeMailbox(parties.mailbox)
    box.add(api_message("note-to-self", rfc822(sender=parties.mailbox, to=parties.mailbox)))

    summary = sync_mailbox(box, db, SyncSettings(), RUN)

    assert summary["skipped_internal_only"] == 1
    assert stored_ids(db, parties.mailbox) == []
