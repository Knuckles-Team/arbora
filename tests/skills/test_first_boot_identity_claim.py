"""The first-boot checklist names the identity claim and the standing grants (ARBORA-IDENTITY-R026.9)."""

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


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
def test_the_checklist_names_the_identity_claim_and_the_standing_grants() -> None:
    text = CHECKLIST.read_text(encoding="utf-8")
    for needed in (
        "arbora-identity setup",
        "IDENTITY_NOT_INITIALIZED",
        "usr:<id>",
        "Never assume it equals the subject",
        "DELEGATION_UNAVAILABLE",
        "IDENTITY_DELEGATION_EXCEEDS_GRANTS",
        "standing_authorizations.json",
    ):
        assert needed in text, needed
