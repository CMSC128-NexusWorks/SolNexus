"""Strict FR-21 input: absent fields stay unchanged; null explicitly clears a value."""

import re
from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

Status = Literal[
    "contacted", "proposal_sent", "awaiting_demo", "follow_up_needed", "closed"
]
# Closing records an outcome (Product Owner, December 8, 2026; gold-analytics-v1.md): a funnel that ends in "closed"
# cannot tell a sale from a dead lead. A lost lead records why; "other" needs a written reason.
CloseOutcome = Literal["won", "lost"]
LostReason = Literal["no_response", "not_interested", "price", "chose_competitor", "duplicate", "other"]

# Shared with the workbook importer (app.imports.adapters), so an imported or import-review value passes
# exactly the rules a dashboard edit does.
EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
MAX_TEXT_LENGTH = 4000


class RowEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_max_length=MAX_TEXT_LENGTH)
    version: int = Field(ge=1)
    reason: str | None = None
    clinic_name: str | None = None
    contact_person: str | None = None
    contact_number: str | None = None
    email: str | None = None
    status_code: Status | None = None
    # Required when status_code becomes "closed"; cross-field rules need the stored row, so writes.edit checks them.
    close_outcome: CloseOutcome | None = None
    lost_reason: LostReason | None = None
    next_action_date: date | None = None
    next_step: str | None = None
    calling_notes: str | None = None
    person_spoken_to: str | None = None
    region: str | None = None
    province: str | None = None
    municipality: str | None = None
    address: str | None = None

    @field_validator("email")
    @classmethod
    def valid_email(cls, value):
        if value is not None:
            if not EMAIL_PATTERN.fullmatch(value):
                raise ValueError("Enter a valid email address")
        return value


class ManualClinicCreate(BaseModel):
    """Fields staff may know when adding an outbound clinic before any conversation exists."""

    model_config = ConfigDict(extra="forbid", str_max_length=MAX_TEXT_LENGTH)
    clinic_name: str = Field(min_length=1, max_length=300)
    contact_person: str | None = None
    contact_number: str | None = None
    email: str | None = None
    status_code: Literal["contacted", "proposal_sent", "awaiting_demo", "follow_up_needed"] | None = None
    next_action_date: date | None = None
    discovery_source: str | None = Field(default=None, max_length=300)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value):
        if value is not None and not EMAIL_PATTERN.fullmatch(value):
            raise ValueError("Enter a valid email address")
        return value


class Confirmation(BaseModel):
    """Staff-reviewed evidence is mandatory; an initial contact alone cannot confirm.

    Exactly one kind of evidence (checked by app.leads.writes.confirm, which answers invalid_evidence): two distinct
    persisted messages, SolTech's question and the lead's later reply; or, for an inquiry opened by a demo booking,
    the stored booking version whose form names the clinic (SNX-74, google-calendar-v1.md "API and dashboard").
    """

    model_config = ConfigDict(extra="forbid", str_max_length=MAX_TEXT_LENGTH)
    version: int = Field(ge=1)
    clinic_name: str = Field(min_length=1, max_length=300)
    question_message_id: UUID | None = None
    reply_message_id: UUID | None = None
    booking_event_id: UUID | None = None
    clinic_id: UUID | None = None
    confirm_source_mapping: Literal[True]
    reason: str = Field(min_length=1)


class InquiryClose(BaseModel):
    """Close an open inquiry as lost without naming its clinic (gold-analytics-v1.md).

    Only a confirmed clinic can be won, so there is no outcome field: closing an inquiry always means lost. A reason
    is required for "other" (checked by app.leads.writes.close_inquiry against the database constraint's rule).
    """

    model_config = ConfigDict(extra="forbid", str_max_length=MAX_TEXT_LENGTH)
    version: int = Field(ge=1)
    lost_reason: LostReason
    reason: str | None = None


class InquiryReopen(BaseModel):
    """Reopen an inquiry closed as lost (SNX-83): it returns to the open lists, its outcome cleared.

    The reason is required: a reopen undoes a recorded loss, so the audit says why. The status may be any open one
    (default follow-up needed), and the follow-up date defaults to today in Manila, so the lead lands in Due today.
    """

    model_config = ConfigDict(extra="forbid", str_max_length=MAX_TEXT_LENGTH)
    version: int = Field(ge=1)
    reason: str = Field(min_length=1)
    status_code: Literal["contacted", "proposal_sent", "awaiting_demo", "follow_up_needed"] = "follow_up_needed"
    next_action_date: date | None = None

    @field_validator("reason")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("Say why the inquiry is reopened")
        return value
