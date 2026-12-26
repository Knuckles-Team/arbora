"""A refusal is never a bare UNAVAILABLE (ARBORA-OPS-R867.1)."""

from __future__ import annotations

import asyncio

import pytest

from arbora.api.error_texts import CODE_MESSAGES
from arbora.api.errors import to_envelope
from arbora.api.invoke.autonomy import (
    CAUSE_UNCALIBRATED,
    HINT_PREVIEW,
    REASON_CONFIRMATION,
    REASON_UNAVAILABLE,
    Verdict,
    require_autonomy_clearance,
    uncalibrated_cause,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.task_plan_schema import (
    CAUSE_UNPUBLISHED,
    CAUSE_UNVERIFIED,
    TaskPlanSchemaPins,
    published_pin,
)
from arbora.security.operation_result import OpError

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.1")


def _refusal(pins: TaskPlanSchemaPins | None) -> OpError | None:
    async def ask(op_id: str, tenant: str, irreversible: bool) -> str:
        published_pin(pins, tenant)
        return "allow"

    return asyncio.run(
        require_autonomy_clearance(
            ask,
            op_id="eg.graph.AddNode",
            tenant="tenant-a",
            is_read=False,
            plan_approved=False,
        )
    )


def _details(error: OpError | None) -> dict[str, object]:
    assert error is not None
    _status, envelope = to_envelope(
        error, op="eg.graph.AddNode", request_id="r1", registry_digest="d1"
    )
    assert envelope["error"]["code"] == "UNAVAILABLE"
    return envelope["error"]["details"]


def test_an_unpublished_task_plan_schema_names_itself_in_the_refusal() -> None:
    pins = TaskPlanSchemaPins(
        {
            "component_id": "c",
            "kind": "k",
            "engine_version": "1",
            "available": True,
            "schema_version": "1",
            "content_digest": "sha256:x",
            "body": {},
        }
    )

    assert _details(_refusal(pins)) == {
        "reason": REASON_UNAVAILABLE,
        "cause": CAUSE_UNPUBLISHED,
        "retry_after_s": 1,
    }


def test_an_unverified_task_plan_schema_names_itself_in_the_refusal() -> None:
    assert _details(_refusal(None)) == {
        "reason": REASON_UNAVAILABLE,
        "cause": CAUSE_UNVERIFIED,
    }


def test_an_unreadable_verdict_without_a_known_cause_still_carries_its_reason() -> None:
    async def ask(op_id: str, tenant: str, irreversible: bool) -> str:
        raise OperationRefused("UNAVAILABLE", {"reason": "free text with spaces"})

    error = asyncio.run(
        require_autonomy_clearance(
            ask,
            op_id="eg.graph.AddNode",
            tenant="t",
            is_read=False,
            plan_approved=False,
        )
    )

    assert _details(error) == {"reason": REASON_UNAVAILABLE}


_ASK_FOR_PLAN = (
    "Nothing has run. Send exactly this call by itself with require_plan set to true. "
    "The answer has the plan that confirms it."
)


def _confirmation(verdict: str) -> OpError | None:
    async def ask(op_id: str, tenant: str, irreversible: bool) -> str:
        return verdict

    return asyncio.run(
        require_autonomy_clearance(
            ask,
            op_id="eg.graph.AddNode",
            tenant="tenant-a",
            is_read=False,
            plan_approved=False,
        )
    )


def _confirmation_details(error: OpError | None) -> dict[str, object]:
    assert error is not None
    _status, envelope = to_envelope(
        error, op="eg.graph.AddNode", request_id="r1", registry_digest="d1"
    )
    assert envelope["error"]["code"] == "CONFIRMATION_REQUIRED"
    return envelope["error"]["details"]


def test_a_confirmation_the_engine_requires_names_its_reason_and_how_to_preview() -> (
    None
):
    assert _confirmation_details(_confirmation("require_confirmation")) == {
        "reason": REASON_CONFIRMATION,
        "hint": HINT_PREVIEW,
        "next_step": _ASK_FOR_PLAN,
    }


def test_an_uncalibrated_engine_says_so_in_the_confirmation() -> None:
    assert _confirmation_details(
        _confirmation(Verdict("require_confirmation", CAUSE_UNCALIBRATED))
    ) == {
        "reason": REASON_CONFIRMATION,
        "hint": HINT_PREVIEW,
        "cause": CAUSE_UNCALIBRATED,
        "next_step": _ASK_FOR_PLAN,
    }


def test_the_engine_record_of_a_cold_start_reads_as_uncalibrated() -> None:
    cold = {"answer": {"type": "autonomy", "value": {"clean_outcomes": 0}}}
    seasoned = {"answer": {"type": "autonomy", "value": {"clean_outcomes": 4}}}

    assert uncalibrated_cause(cold) == CAUSE_UNCALIBRATED
    assert uncalibrated_cause(seasoned) is None


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        (
            "the engine answered the library with an unknown shape",
            "the_engine_answered_the_library_with_an_unknown_shape",
        ),
        # A path, a value or an exception text is not a phrase and stays in the log.
        ("cannot open /srv/data/key.pem", None),
        ("Token abc123 is wrong", None),
    ],
)
def test_a_reason_that_arbora_writes_itself_reaches_the_caller(
    written: str, shown: str | None
) -> None:
    refusal = OpError("UNAVAILABLE", {"reason": written})
    _status, envelope = to_envelope(
        refusal, op="agents.library.get", request_id="r1", registry_digest="d1"
    )
    assert envelope["error"]["details"].get("reason") == shown


@pytest.mark.spec("ARBORA-A2A-R024")
@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("PEER_UNKNOWN", 404),
        ("PEER_CREDENTIAL_UNAVAILABLE", 503),
        ("FEDERATION_SCOPE_WIDER", 403),
        ("TOPIC_NOT_IN_SCOPE", 403),
        ("TRANSPORT_UNAVAILABLE", 503),
        ("MESSAGE_NOT_TEXT", 400),
    ],
)
def test_a_federation_refusal_keeps_its_own_code(code: str, status: int) -> None:
    answered, body = to_envelope(
        OpError(code), op="a2a.federation.forward", request_id="r", registry_digest="d"
    )
    assert (answered, body["error"]["code"]) == (status, code)
    assert body["error"]["message"] == CODE_MESSAGES[code]


@pytest.mark.spec("ARBORA-OPS-R867.1")
def test_a_plan_mismatch_says_what_changed() -> None:
    refusal = OpError("PLAN_MISMATCH", {"reason": "the record changed"})
    _, body = to_envelope(refusal, op="x", request_id="r", registry_digest="d")
    assert body["error"]["details"] == {"reason": "the_record_changed"}
