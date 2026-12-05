"""Every admission path takes its tenant from the configured rules (ARBORA-IDENTITY-R033.2)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "arbora"
ADMISSION = ("security", "api/http", "mcp_server", "identity", "gateway")
#: A read of an IdP tenant claim by name off a claims mapping.
DIRECT = re.compile(r"claims\.get\(\s*[\"'](tenant_id|tenant|org_id|tid|org)[\"']")
#: The one deliberate reader: the locally issued token names its own tenant claim.


@pytest.mark.spec("ARBORA-IDENTITY-R033.2")
def test_no_admission_path_reads_a_tenant_claim_directly() -> None:
    found: list[str] = []
    for part in ADMISSION:
        for path in sorted((ROOT / part).rglob("*.py")):
            relative = path.relative_to(ROOT).as_posix()
            if relative == "security/tenant_rules.py":
                continue
            for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
                if DIRECT.search(line):
                    found.append(f"{relative}:{number}")
    # The locally issued bearer validates its own tenant claim by contract.
    assert found == ["security/request_identity.py:348"], found
    text = (ROOT / "security/request_identity.py").read_text("utf-8").splitlines()
    assert "VerifiedLocalBearer" in "\n".join(text[300:340])


@pytest.mark.spec("ARBORA-IDENTITY-R033.2")
def test_the_identity_doc_names_the_rules_and_refusal_codes() -> None:
    doc = (ROOT.parent / "docs" / "identity.md").read_text("utf-8")
    assert "## External identity provider" in doc
    for token in (
        "ARBORA_TENANT_RULES",
        "group_prefix",
        "group_regex",
        "TENANT_UNRESOLVED",
        "TENANT_AMBIGUOUS",
        "TENANT_INVALID",
        "TENANT_RULE_INVALID",
    ):
        assert token in doc, token
