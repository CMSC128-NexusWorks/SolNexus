"""The structured output every provider must return (conversation-enrichment-v1.md, "Output", prompt version v1).

The same Pydantic model is sent to the provider as the response schema and used to re-validate the answer, because a
provider may ignore some constraints (Gemini's constrained decoding ignores string lengths, for example). Every field
is required: an absent fact has an explicit empty or "unknown"/"none" value, so a missing field is a schema error
rather than a silent default. Changing this model is a prompt change: bump PROMPT_VERSION in prompt_v1.py.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CustomerIntent = Literal[
    "demo_request", "pricing_inquiry", "feature_question", "existing_customer_support", "not_a_lead", "other"
]
Urgency = Literal["low", "medium", "high"]
ClinicType = Literal[
    "dental",
    "pediatric",
    "obgyn",
    "family_medicine",
    "dermatology",
    "diagnostic_center",
    "multi_specialty",
    "hospital",
    "other",
    "unknown",
]
Objection = Literal[
    "price", "timing", "missing_feature", "competitor", "data_migration", "internet_reliability", "needs_approval"
]
StageSignal = Literal[
    "none", "demo_requested", "proposal_requested", "proposal_sent", "verbal_yes", "chose_competitor", "not_interested"
]
Sentiment = Literal["positive", "neutral", "negative"]


class ConversationInsight(BaseModel):
    """What a sales conversation says, in fixed fields staff and gold can use. An AI suggestion, never staff data."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(max_length=280, description="What the prospect wants and where things stand, in English.")
    topic: str = Field(max_length=60, description="A short label for the conversation.")
    customer_intent: CustomerIntent = Field(description="The main reason the prospect wrote.")
    urgency: Urgency = Field(description="How soon the prospect needs SolTech to act.")
    clinic_type: ClinicType = Field(description="Only when the text says so; otherwise unknown.")
    pain_points: list[str] = Field(max_length=3, description="Up to 3 problems the prospect wants solved.")
    objections: list[Objection] = Field(max_length=7, description="What is holding the prospect back.")
    stage_signal: StageSignal = Field(description="The latest sales signal in the conversation.")
    sentiment: Sentiment = Field(description="The prospect's overall tone.")
    suggested_next_step: str = Field(max_length=140, description="A suggestion for staff; never applied automatically.")
    evidence_message_ids: list[str] = Field(
        max_length=20, description="Labels (m1, m2, ...) of the messages these fields rely on."
    )
