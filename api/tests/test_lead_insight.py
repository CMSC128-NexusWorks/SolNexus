"""The lead `insight` object (FR-13; conversation-enrichment-v1.md "How the insights are used").

Insights reach the API through silver.leads' ai_* columns. These tests set those columns on test_leads' synthetic
silver publication and check the one `insight` object the API returns instead of them.
"""

import json

from sqlalchemy import text

from test_leads import clinic, db  # noqa: F401 - db is a fixture used by name


def test_a_lead_without_a_current_insight_has_a_null_insight(db, signed_in):
    identity = clinic(db)

    assert signed_in.get("/api/v1/leads/" + identity).json()["insight"] is None


def test_a_lead_carries_its_current_ai_insight_as_one_object(db, signed_in):
    identity = clinic(db)
    db.execute(text("INSERT INTO silver.leads(lead_id, record_type, clinic_id, clinic_name_state, interaction_count) "
                    "SELECT :id, 'clinic', :id, 'confirmed', 0 WHERE NOT EXISTS "
                    "(SELECT 1 FROM silver.leads WHERE lead_id = :id)"), {"id": identity})
    fields = {
        "topic": "Offline mode",
        "objections": ["internet_reliability"],
        "pain_points": ["paper charts"],
        "sentiment": "positive",
        "suggested_next_step": "Offer a demo of offline charting.",
        "evidence_message_ids": ["internal-id"],
    }
    db.execute(
        text(
            """UPDATE silver.leads SET ai_summary = 'Wants offline charting for two branches.', ai_urgency = 'high',
                   ai_intent = 'demo_request', ai_insight = CAST(:fields AS jsonb),
                   ai_parser_version = 'llm:gemini:gemini-3.5-flash-lite/v1', ai_generated_at = now()
             WHERE lead_id = :id AND record_type = 'clinic'"""
        ),
        {"id": identity, "fields": json.dumps(fields)},
    )

    lead = signed_in.get("/api/v1/leads/" + identity).json()
    row = next(r for r in signed_in.get("/api/v1/leads?q=harbor").json()["items"] if r["lead_id"] == identity)

    insight = lead["insight"]
    assert insight["summary"] == "Wants offline charting for two branches." and insight["urgency"] == "high"
    assert (insight["provider"], insight["model"], insight["prompt_version"]) == ("gemini", "gemini-3.5-flash-lite", "v1")
    assert insight["objections"] == ["internet_reliability"] and insight["topic"] == "Offline mode"
    assert "evidence_message_ids" not in insight and not any(key.startswith("ai_") for key in lead)
    assert row["insight"] == insight
