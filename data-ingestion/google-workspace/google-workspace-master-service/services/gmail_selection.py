"""Gmail message selection, rules v1: which messages are client communication (SNX-77).

docs/contracts/gmail-selection-v1.md is the specification; this module is its rule chain, as a pure function: no
database and no network. The sync gives it one message's metadata (labels and the few headers the rules read),
the selection settings, and the facts the database knows (which threads are stored, which people are known); it
returns include-or-skip with the deciding rule's code. Rules are evaluated in order and the first match decides:

    0 not_exchanged_mail  skip     DRAFT, SPAM, TRASH or CHAT label
    1 known_thread        include  the thread already has a stored (or, this run, included) message
    2 known_participant   include  an external participant is a confirmed identity, open inquiry or clinic email
    3 include_label       include  the staff's include label (GMAIL_INCLUDE_LABEL_ID)
    4 internal_only       skip     every participant is internal (or there is no participant at all)
    5 automated           skip     list headers, bulk precedence, Auto-Submitted, or a no-reply sender
    6 gmail_category      skip     Promotions, Social, Updates or Forums
    7 excluded_sender     skip     every external participant is on GMAIL_EXCLUDED_SENDERS
    8 external_contact    include  anything else: an external person remains

Rules 1 to 3 come before the noise rules on purpose: known conversations and people stay whole even when a message
looks automated (a clinic's out-of-office reply). In label-only mode (GMAIL_LABEL_ID), the listing already holds only
labelled mail, so every candidate rule 0 does not skip is included as `label_only`. No LLM decides anything here:
the same message and rules version always get the same decision.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from email.utils import getaddresses
from typing import Any

from services.gmail_parsing import canonical_address

# A rule change, a new rule, a different order or header list is a new version (contract, Configuration).
RULES_VERSION = "v1"
# The only headers selection reads, requested with format=metadata so a skipped message's body is never downloaded.
METADATA_HEADERS = ("From", "To", "Cc", "Bcc", "List-Unsubscribe", "List-Id", "Precedence", "Auto-Submitted")

NOT_EXCHANGED_LABELS = frozenset({"DRAFT", "SPAM", "TRASH", "CHAT"})
CATEGORY_LABELS = frozenset({"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_UPDATES", "CATEGORY_FORUMS"})
BULK_PRECEDENCE = frozenset({"bulk", "list", "junk"})
NO_REPLY_LOCAL_PARTS = frozenset({"noreply", "no-reply", "donotreply", "do-not-reply", "mailer-daemon", "postmaster"})
PARTICIPANT_HEADERS = ("from", "to", "cc", "bcc")

# The scan counts' key for each decision: one flat key per rule, so they fit the scan API's counts (dict[str, int]).
# Rule 0 keeps the key the Gmail sync has always used.
SKIPPED_BY_LABEL = "skipped_by_label"


@dataclass(frozen=True)
class MessageMetadata:
    """What selection reads about one message: IDs, labels and the METADATA_HEADERS (names lowercased)."""

    message_id: str
    thread_id: str | None
    label_ids: frozenset[str]
    headers: Mapping[str, tuple[str, ...]]

    @classmethod
    def from_gmail(cls, item: dict[str, Any]) -> MessageMetadata:
        """From a users.messages.get response in format=metadata."""
        headers: dict[str, list[str]] = {}
        for header in (item.get("payload") or {}).get("headers") or []:
            headers.setdefault(str(header.get("name", "")).lower(), []).append(str(header.get("value", "")))
        return cls(
            message_id=item["id"],
            thread_id=item.get("threadId"),
            label_ids=frozenset(item.get("labelIds") or ()),
            headers={name: tuple(values) for name, values in headers.items()},
        )

    def first(self, name: str) -> str | None:
        values = self.headers.get(name.lower())
        return values[0] if values else None

    def participants(self) -> tuple[str, ...]:
        """Every address in From, To, Cc and Bcc, canonical, in order, without duplicates."""
        raw = [value for name in PARTICIPANT_HEADERS for value in self.headers.get(name, ())]
        addresses = (canonical_address(address) for _name, address in getaddresses(raw) if "@" in address)
        return tuple(dict.fromkeys(addresses))

    def sender(self) -> str | None:
        found = [canonical_address(address) for _name, address in getaddresses(list(self.headers.get("from", ())))]
        return next((address for address in found if "@" in address), None)


@dataclass(frozen=True)
class SelectionSettings:
    """The selection configuration (contract, Configuration). Empty settings select by the rules alone."""

    internal_domains: frozenset[str]
    # Full addresses ("billing@vendor.example.test") or domains ("vendor.example.test", subdomains included).
    excluded_senders: frozenset[str] = frozenset()
    include_label_id: str | None = None
    # GMAIL_LABEL_ID set: only labelled mail is listed, and rules 1 to 8 do not apply.
    label_only: bool = False


@dataclass(frozen=True)
class KnownFacts:
    """What the database (and this run) already knows, looked up once per page by the sync (step 4)."""

    # Threads with a message in bronze, plus threads this run has already decided to include.
    threads: frozenset[str] = field(default_factory=frozenset)
    # Canonical addresses with an active staff-confirmed mapping, an open inquiry, or a clinic email.
    participants: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class Decision:
    include: bool
    rule: str

    @property
    def count_key(self) -> str:
        if self.rule == "not_exchanged_mail":
            return SKIPPED_BY_LABEL
        return f"{'included' if self.include else 'skipped'}_{self.rule}"

    @property
    def payload(self) -> dict[str, str]:
        """What an included message records in parsed_payload["selection"]."""
        return {"rule": self.rule, "rules_version": RULES_VERSION}


def decide(message: MessageMetadata, settings: SelectionSettings, known: KnownFacts) -> Decision:
    """Rules v1, first match wins (see the module docstring)."""
    if message.label_ids & NOT_EXCHANGED_LABELS:
        return Decision(False, "not_exchanged_mail")
    if settings.label_only:
        return Decision(True, "label_only")
    if message.thread_id is not None and message.thread_id in known.threads:
        return Decision(True, "known_thread")
    external = [p for p in message.participants() if not is_internal(p, settings.internal_domains)]
    if any(p in known.participants for p in external):
        return Decision(True, "known_participant")
    if settings.include_label_id and settings.include_label_id in message.label_ids:
        return Decision(True, "include_label")
    if not external:
        return Decision(False, "internal_only")
    if is_automated(message):
        return Decision(False, "automated")
    if message.label_ids & CATEGORY_LABELS:
        return Decision(False, "gmail_category")
    if settings.excluded_senders and all(matches_any(p, settings.excluded_senders) for p in external):
        return Decision(False, "excluded_sender")
    return Decision(True, "external_contact")


def is_internal(address: str, internal_domains: Iterable[str]) -> bool:
    """SolTech's own address: its domain is an internal domain or a subdomain of one."""
    return matches_any(address, internal_domains)


def matches_any(address: str, entries: Iterable[str]) -> bool:
    """An entry with "@" is one exact address; any other entry is a domain, matching its subdomains too."""
    domain = address.rpartition("@")[2]
    for entry in entries:
        if "@" in entry:
            if address == entry:
                return True
        elif domain == entry or domain.endswith("." + entry):
            return True
    return False


def is_automated(message: MessageMetadata) -> bool:
    """Rule 5: mailing-list headers, bulk precedence, an Auto-Submitted value other than "no", or a no-reply sender."""
    if message.first("List-Unsubscribe") is not None or message.first("List-Id") is not None:
        return True
    if (message.first("Precedence") or "").strip().lower() in BULK_PRECEDENCE:
        return True
    auto_submitted = message.first("Auto-Submitted")
    # RFC 3834: "no" means a person sent it; any other value (auto-generated, auto-replied, ...) is automatic.
    if auto_submitted is not None and auto_submitted.split(";")[0].strip().lower() != "no":
        return True
    sender = message.sender()
    return sender is not None and sender.partition("@")[0] in NO_REPLY_LOCAL_PARTS
