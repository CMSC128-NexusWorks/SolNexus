"""The committed API contract (contracts/master-api.openapi.json) matches what the code actually serves."""

from __future__ import annotations

from export_openapi import CONTRACT_PATH, render_contract


def test_committed_contract_matches_the_code():
    # A change to routes or models must come with a regenerated contract: python export_openapi.py
    assert CONTRACT_PATH.read_text(encoding="utf-8") == render_contract(), (
        "contracts/master-api.openapi.json is out of date; run `python export_openapi.py` in the master service"
    )
