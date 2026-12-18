"""The first-boot checklist names the identity claim and the standing grants (ARBORA-DEPLOY-R013.8)."""

from __future__ import annotations

from pathlib import Path

import pytest

CHECKLIST = (
    Path(__file__).resolve().parents[2]
    / "arbora"
    / "skills"
    / "arbora-deployment"
    / "references"
    / "first-boot-verification.md"
)


@pytest.mark.spec("ARBORA-DEPLOY-R013.8")
def test_the_checklist_names_the_identity_claim_and_the_standing_grants() -> None:
    text = CHECKLIST.read_text(encoding="utf-8")
    for needed in (
        "config initialize",
        "IDENTITY_NOT_INITIALIZED",
        "principal_id",
        "DELEGATION_UNAVAILABLE",
        "standing_authorizations.json",
    ):
        assert needed in text, needed
