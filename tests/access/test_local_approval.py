"""Who decides without sign-in: the local person, by a marked record (ARBORA-IDENTITY-R004.6)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from arbora.access import local_approval
from arbora.access.approval_decision import ApprovalRefusal, Gate
from arbora.access.local_approval import LocalApprovalAuthority
from arbora.api.refusal_shapes import SENTENCE
from arbora.security import anonymous
from arbora.security.local_access import LocalAccess
from tests.access.test_approval_decision import GATE, NOW, Case, T

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-IDENTITY-R004.6")]

PERSON = "anonymous"


def _case(over: str = "", run: str = "", key: bytes = b"k" * 32) -> Case:
    case = Case()
    case.authority = LocalApprovalAuthority(None, case.records, key=key)
    case.propose_as(PERSON, over)
    assert case.expected is not None
    case.expected["asked_by_run"] = run
    case.expected["asked_at"] = "40001"
    case.lease["grant"] = dict(case.expected)
    return case


async def _reason(case: Case, subject: str = PERSON, *, here: bool = True) -> str:
    with pytest.raises(ApprovalRefusal) as refused:
        await case.record(subject, here=here)
    return refused.value.reason


@pytest.mark.parametrize(
    ("over", "run", "own"), [("", "", True), ("agent run", "", False), ("", "i", False)]
)
async def test_the_local_person_approves_what_they_or_a_run_asked_for(
    over: str, run: str, own: bool
) -> None:
    case = _case(over, run)
    await case.approve(PERSON, here=True)
    done = await case.verify()
    assert (done.person, done.own_request) == (PERSON, own)


async def test_nobody_else_and_no_other_way_decides() -> None:
    assert await _reason(_case(), "guest") == "decider_not_a_person"
    assert await _reason(_case(), here=False) == "decider_not_a_person"


@pytest.mark.parametrize("gate", ["money", "two_person"])
async def test_money_and_two_people_keep_their_rules(gate: str) -> None:
    case = _case()
    case.gate = Gate(GATE.approver_roles, **{gate: True})
    assert await _reason(case) in {
        "money_needs_a_signed_in_person",
        "two_people_not_recordable",
    }


def _forged(row: dict[str, Any]) -> None:
    del row["mark"]


def _changed(row: dict[str, Any]) -> None:
    row["mfa_at_ms"] = NOW + 1


def _narrowed(row: dict[str, Any]) -> None:
    row["marked"] = [name for name in row["marked"] if name != "request"]


@pytest.mark.parametrize("change", [_forged, _changed, _narrowed])
async def test_a_record_without_the_mark_is_no_decision(
    change: Any, caplog: pytest.LogCaptureFixture
) -> None:
    case = _case()
    await case.approve(PERSON, here=True)
    [row] = case.records.rows.values()
    change(row)
    assert await case.reason() == "decider_unknown"
    assert "without the mark" in caplog.text


async def test_the_mark_of_another_process_and_another_request_do_not_count() -> None:
    first, second = _case(), _case(key=b"x" * 32)
    await first.approve(PERSON, here=True)
    second.records.rows.update(first.records.rows)
    second.lease = first.lease
    assert await second.reason() == "decider_unknown"

    assert first.expected is not None
    first.expected["arguments"] = "another"
    first.lease["grant"] = dict(first.expected)
    assert await first.reason() == "decider_unknown"


async def test_what_arbora_approves_by_itself_is_marked_too() -> None:
    case = _case()
    await case.authority.record_auto(T, "plan", {"approver": PERSON})
    assert await case.authority.auto_of(T, "plan") is not None
    [row] = case.records.rows.values()
    _forged(row)
    assert await case.authority.auto_of(T, "plan") is None


@pytest.mark.spec("ARBORA-IDENTITY-R004.6.2")
async def test_only_a_page_that_another_process_serves_now_is_another_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """After a restart the new process decides what the old one asked."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    own, other = LocalAccess(18765), LocalAccess(40002)
    own.also_serve(40001)
    own.note_page(40001, full=False)
    other.note_page(40002, full=False)
    monkeypatch.setattr(anonymous, "_ACCESS", own)
    assert anonymous.page_port() == "40001"
    asked = {port: anonymous.another_page(port) for port in (40001, 40002)}
    assert asked == {40001: False, 40002: True}
    other.close()
    assert not anonymous.another_page(40002)
    own.close()


@pytest.mark.spec("ARBORA-IDENTITY-R004.6.2")
async def test_what_another_arbora_asked_is_not_decided_here(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_approval, "another_page", (40002).__eq__)
    case = _case()
    assert case.expected is not None
    case.expected["asked_at"] = "40002"
    case.lease["grant"] = dict(case.expected)
    assert await _reason(case) == "asked_by_another_arbora"


@pytest.mark.spec("ARBORA-IDENTITY-R004.6.2")
@pytest.mark.parametrize(
    ("asked_at", "reason"),
    [
        ("", "asked_without_a_page"),
        ("page", "asked_at_unreadable"),
        ("-1", "asked_at_unreadable"),
        ("²", "asked_at_unreadable"),
    ],
)
async def test_a_request_without_a_readable_page_is_asked_again(
    asked_at: str, reason: str
) -> None:
    case = _case()
    assert case.expected is not None
    case.expected["asked_at"] = asked_at
    case.lease["grant"] = dict(case.expected)
    assert await _reason(case) == reason
    assert SENTENCE.fullmatch(local_approval._ASK_AGAIN)
