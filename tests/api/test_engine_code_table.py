"""Arbora's table knows every refusal code of the engine it is locked to."""

from __future__ import annotations

import json
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.engine_errors import ENGINE_ERRORS
from arbora.api.engine_refusals import _BY_STATUS, UNSETTLED_REFUSALS
from arbora.api.errors import EngineRefusal, to_envelope
from arbora.api.http.refusal_headers import refusal_headers
from arbora.api.invoke import pipeline
from arbora.api.invoke.pipeline import OpError

pytestmark = pytest.mark.spec("ARBORA-OPS-R009.15")

LISTED = json.loads(Path(__file__).with_name("engine_codes.json").read_text())


def test_the_list_is_the_one_of_the_installed_engine() -> None:
    assert LISTED["medulla"] == version("medulla")


def test_every_code_of_the_engine_has_its_status() -> None:
    assert len(LISTED["codes"]) > 1400
    assert sorted(set(LISTED["codes"]) - ENGINE_ERRORS.keys()) == []


def test_a_code_stands_in_one_group_only() -> None:
    codes = [code for _, group in _BY_STATUS for code in group.split()]
    assert len(codes) == len(set(codes))


def _answered(code: str) -> str:
    _status, envelope = to_envelope(
        EngineRefusal(code), op="spec.status", request_id="r", registry_digest="d"
    )
    return envelope["error"]["code"]


def test_no_code_of_the_engine_becomes_internal() -> None:
    hidden = [c for c in LISTED["codes"] if _answered(c) == "INTERNAL"]
    assert set(hidden) <= {"INTERNAL"}


@pytest.mark.parametrize(
    ("codes", "status"),
    [
        ("SIGNAL_CROSS_TENANT ER_CROSS_TENANT", 404),
        ("FRICTION_SELF_APPROVED REPAIR_SELF_APPROVED TIER_SELF_REVIEW", 403),
        ("ACTION_NEEDS_APPROVAL REVIEW_APPROVAL_REQUIRED PROPOSAL_UNAPPROVED", 409),
        ("LINK_APPROVER_MISSING RETENTION_LEGAL_HOLD ER_DRIFT_HOLD", 409),
        ("DESIGNATION_INDEX_CAPACITY_EXCEEDED", 413),
        ("USAGE_STORE_FAILED GENERATION_RECEIPT_FAILED", 503),
    ],
)
def test_the_status_says_who_can_repair_it(codes: str, status: int) -> None:
    assert {ENGINE_ERRORS[code] for code in codes.split()} == {(status, False)}


def test_a_write_ahead_of_the_reasoning_may_be_sent_again() -> None:
    """The caller repeats it; arbora does not, and names no waiting time."""
    refusal = EngineRefusal("ENTAILMENTS_BEHIND")
    status, envelope = to_envelope(
        refusal, op="spec.status", request_id="r", registry_digest="d"
    )
    assert (status, envelope["error"]["retryable"]) == (409, True)
    assert ENGINE_ERRORS["SHACL_VIOLATION"] == (400, False)
    assert "Retry-After" not in refusal_headers(status, envelope)


def test_a_used_up_budget_does_not_invite_a_repeat() -> None:
    codes = ("BUDGET_EXHAUSTED", "MEMORY_TENANT_QUOTA_EXCEEDED", "USAGE_STORE_FAILED")
    for code in codes:
        status, envelope = to_envelope(
            EngineRefusal(code), op="spec.status", request_id="r", registry_digest="d"
        )
        assert "Retry-After" not in refusal_headers(status, envelope), code


def _dispatched(*, governed: bool, code: str) -> str:
    call: Any = SimpleNamespace(
        governed=governed, op=SimpleNamespace(id="usage.record")
    )
    refusal = OpError(code, {}, source="engine")
    return pipeline._refused_dispatch(call, "audit:1", refusal).code


@pytest.mark.parametrize("code", sorted(UNSETTLED_REFUSALS))
def test_a_store_failure_under_a_write_is_an_unknown_outcome(code: str) -> None:
    assert _dispatched(governed=True, code=code) == "INDETERMINATE"
    assert _dispatched(governed=False, code=code) == code
    assert _dispatched(governed=True, code="NOT_FOUND") == "NOT_FOUND"
