"""Gmail selection rules v1 (services.gmail_selection): pure functions, no database, no network.

Messages are in the shape of users.messages.get with format=metadata, with synthetic people (example.test). The
contract's test-data table (docs/contracts/gmail-selection-v1.md) is checked case by case at the end.
"""

from __future__ import annotations

import pytest

from services.gmail_selection import (
    RULES_VERSION,
    Decision,
    KnownFacts,
    MessageMetadata,
    SelectionSettings,
    decide,
)

ACCOUNT = "sales@soltech.example.test"
SETTINGS = SelectionSettings(
    internal_domains=frozenset({"soltech.example.test"}),
    excluded_senders=frozenset({"cloudhost-vendor.example.test", "alerts@bank.example.test"}),
    include_label_id="Label_SolNexus",
)
NOTHING_KNOWN = KnownFacts()


def message(
    sender: str = "Dr. Ana Reyes <ana.reyes@reyesfamilyclinic.example.test>",
    to: str = f"SolTech <{ACCOUNT}>",
    labels: tuple[str, ...] = ("INBOX",),
    thread: str = "thr-1",
    **headers: str,
) -> MessageMetadata:
    """One message in Gmail's format=metadata shape. Extra headers by name, e.g. Auto_Submitted="auto-replied"."""
    header_list = [{"name": "From", "value": sender}, {"name": "To", "value": to}]
    header_list += [{"name": name.replace("_", "-"), "value": value} for name, value in headers.items()]
    return MessageMetadata.from_gmail(
        {"id": "msg-1", "threadId": thread, "labelIds": list(labels), "payload": {"headers": header_list}}
    )


def rule(meta: MessageMetadata, known: KnownFacts = NOTHING_KNOWN, settings: SelectionSettings = SETTINGS) -> str:
    return decide(meta, settings, known).rule


# --- each rule ---


@pytest.mark.parametrize("label", ["DRAFT", "SPAM", "TRASH", "CHAT"])
def test_rule_0_mail_that_was_not_exchanged_is_skipped_first(label):
    known = KnownFacts(threads=frozenset({"thr-1"}))

    assert decide(message(labels=("INBOX", label)), SETTINGS, known) == Decision(False, "not_exchanged_mail")


def test_rule_1_a_message_in_a_known_thread_is_included():
    assert rule(message(), KnownFacts(threads=frozenset({"thr-1"}))) == "known_thread"


def test_rule_2_a_known_person_is_included_whatever_the_message_looks_like():
    known = KnownFacts(participants=frozenset({"ana.reyes@reyesfamilyclinic.example.test"}))

    assert rule(message(labels=("INBOX", "CATEGORY_UPDATES"), List_Unsubscribe="<mailto:u@x.test>"), known) == (
        "known_participant"
    )


def test_rule_3_the_staff_label_includes_anything():
    automated = message(sender="no-reply@clinicnetwork-ph.example.test", labels=("INBOX", "Label_SolNexus"))

    assert rule(automated) == "include_label"


def test_rule_4_staff_to_staff_mail_is_skipped():
    internal = message(sender="Onboarding <onboarding@soltech.example.test>", to=ACCOUNT)

    assert decide(internal, SETTINGS, NOTHING_KNOWN) == Decision(False, "internal_only")


def test_rule_4_covers_subdomains_and_a_message_with_no_participants():
    branch = message(sender="ops@cebu.soltech.example.test", to=ACCOUNT)
    nobody = MessageMetadata.from_gmail({"id": "m", "threadId": "t", "labelIds": ["INBOX"], "payload": {"headers": []}})

    assert rule(branch) == rule(nobody) == "internal_only"


@pytest.mark.parametrize(
    "headers",
    [
        {"List_Unsubscribe": "<mailto:unsubscribe@news.example.test>"},
        {"List_Id": "Weekly <weekly.news.example.test>"},
        {"Precedence": "Bulk"},
        {"Auto_Submitted": "auto-generated"},
        {"Auto_Submitted": "auto-replied; owner-email=x@example.test"},
    ],
)
def test_rule_5_automated_mail_is_skipped(headers):
    assert decide(message(**headers), SETTINGS, NOTHING_KNOWN) == Decision(False, "automated")


@pytest.mark.parametrize(
    "sender", ["noreply@x.example.test", "No-Reply@x.example.test", "MAILER-DAEMON@x.example.test"]
)
def test_rule_5_no_reply_senders_are_automated(sender):
    assert rule(message(sender=sender)) == "automated"


def test_rule_5_auto_submitted_no_means_a_person_sent_it():
    assert rule(message(Auto_Submitted="no")) == "external_contact"


@pytest.mark.parametrize("category", ["CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_UPDATES", "CATEGORY_FORUMS"])
def test_rule_6_gmail_categories_are_skipped(category):
    assert rule(message(labels=("INBOX", category))) == "gmail_category"


def test_rule_7_excluded_senders_by_domain_subdomain_or_address():
    by_domain = message(sender="billing@cloudhost-vendor.example.test")
    by_subdomain = message(sender="noc@eu.cloudhost-vendor.example.test")
    by_address = message(sender="alerts@bank.example.test")
    other_at_bank = message(sender="manager@bank.example.test")

    assert [rule(by_domain), rule(by_subdomain), rule(by_address)] == ["excluded_sender"] * 3
    assert rule(other_at_bank) == "external_contact"  # an address entry excludes that address only


def test_rule_7_needs_every_external_participant_excluded():
    # A vendor copying a real prospect is not vendor-only mail.
    mixed = message(sender="billing@cloudhost-vendor.example.test", to=f"{ACCOUNT}, owner@clinic.example.test")

    assert rule(mixed) == "external_contact"


def test_rule_8_an_unknown_external_person_is_included_in_either_direction():
    inbound = message()
    outreach = message(sender=f"SolTech <{ACCOUNT}>", to="Lakeview Clinic <info@lakeviewclinic.example.test>")

    assert rule(inbound) == rule(outreach) == "external_contact"


# --- order: known conversations and people win over the noise rules ---


def test_a_known_threads_auto_reply_is_included_not_skipped_as_automated():
    auto_reply = message(Auto_Submitted="auto-replied")

    assert rule(auto_reply, KnownFacts(threads=frozenset({"thr-1"}))) == "known_thread"
    assert rule(auto_reply) == "automated"


def test_internal_mail_is_internal_even_when_it_is_also_automated():
    assert rule(message(sender="no-reply@soltech.example.test", to=ACCOUNT)) == "internal_only"


# --- label-only mode, counts and the recorded payload ---


def test_label_only_mode_includes_every_candidate_except_not_exchanged_mail():
    label_only = SelectionSettings(internal_domains=SETTINGS.internal_domains, label_only=True)

    assert rule(message(Auto_Submitted="auto-generated"), settings=label_only) == "label_only"
    assert rule(message(labels=("DRAFT",)), settings=label_only) == "not_exchanged_mail"


def test_counts_use_one_flat_key_per_rule_and_keep_the_old_label_key():
    assert Decision(True, "known_thread").count_key == "included_known_thread"
    assert Decision(False, "automated").count_key == "skipped_automated"
    assert Decision(False, "not_exchanged_mail").count_key == "skipped_by_label"


def test_an_included_message_records_its_rule_and_rules_version():
    assert Decision(True, "external_contact").payload == {"rule": "external_contact", "rules_version": RULES_VERSION}


def test_header_names_are_matched_case_insensitively():
    meta = MessageMetadata.from_gmail(
        {
            "id": "m",
            "threadId": "t",
            "labelIds": ["INBOX"],
            "payload": {
                "headers": [{"name": "from", "value": "x@clinic.example.test"}, {"name": "LIST-ID", "value": "l"}]
            },
        }
    )

    assert rule(meta) == "automated"


# --- the contract's test-data table, case by case ---

KNOWN_AFTER_FIRST_SYNC = KnownFacts(
    threads=frozenset({"thr-reyes"}), participants=frozenset({"jose.pena@penapediatrics.example.test"})
)


@pytest.mark.parametrize(
    ("meta", "expected"),
    [
        (
            message(sender="news@clinicops-ph.example.test", List_Unsubscribe="<mailto:u@x.test>"),
            Decision(False, "automated"),
        ),
        (
            message(sender="Calendly <notifications@calendly.example.test>", Auto_Submitted="auto-generated"),
            Decision(False, "automated"),
        ),
        (message(sender="onboarding@soltech.example.test", to=ACCOUNT), Decision(False, "internal_only")),
        (message(sender="billing@cloudhost-vendor.example.test"), Decision(False, "excluded_sender")),
        (
            message(sender="invites@medtech-expo.example.test", labels=("INBOX", "CATEGORY_PROMOTIONS")),
            Decision(False, "gmail_category"),
        ),
        (message(sender="owner@new-clinic.example.test"), Decision(True, "external_contact")),
        (message(thread="thr-reyes", Auto_Submitted="auto-replied"), Decision(True, "known_thread")),
        (
            message(sender="jose.pena@penapediatrics.example.test", labels=("INBOX", "CATEGORY_UPDATES")),
            Decision(True, "known_participant"),
        ),
        (
            message(sender="no-reply@clinicnetwork-ph.example.test", labels=("INBOX", "Label_SolNexus")),
            Decision(True, "include_label"),
        ),
        (message(sender=ACCOUNT, to="info@lakeviewclinic.example.test"), Decision(True, "external_contact")),
    ],
    ids=[
        "newsletter",
        "calendly-notification",
        "staff-to-staff",
        "vendor-invoice",
        "promotions-unknown-sender",
        "first-email-unknown-clinic",
        "auto-reply-in-stored-thread",
        "known-clinic-under-updates",
        "staff-labelled",
        "outreach",
    ],
)
def test_the_contracts_test_data_table(meta, expected):
    assert decide(meta, SETTINGS, KNOWN_AFTER_FIRST_SYNC) == expected
