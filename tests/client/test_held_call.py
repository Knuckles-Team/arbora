"""``arbora tools run`` and a call that waits for a yes (ARBORA-OPS-R867.12)."""

from __future__ import annotations

import io
import json
import sys
from collections.abc import Mapping
from typing import Any

import pytest

from arbora.client import tools_cli
from arbora.client.http import OperationError
from arbora.core import environment
from tests.client._stub_transport import StubTransport, identity_reader

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.12")

PLAN = "arbora_plan:" + "a" * 48
RUN = ["run", "m/tool/alpha", "--json", '{"name": "a\\u202eb"}']


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _held(code: str = "CONFIRMATION_REQUIRED", **details: Any) -> OperationError:
    return OperationError(code, {"code": code, "details": details})


def _door(*, approval: bool = False, effect: str = "write") -> StubTransport:
    def answer(_params: Any, headers: Mapping[str, str]) -> Any:
        if headers.get("arbora-plan-ref") != PLAN:
            raise _held(plan_ref=PLAN, op="fleet.call", effect=effect)
        if approval:
            raise _held("APPROVAL_REQUIRED", approval_id="action_approval:1")
        return {"done": True}

    return StubTransport({"fleet.call": answer})


@pytest.fixture(autouse=True)
def _configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(environment, "read_env", identity_reader())


def _at_terminal(monkeypatch: pytest.MonkeyPatch, answer: str) -> _Terminal:
    seen = _Terminal()
    monkeypatch.setattr(sys, "stdin", _Terminal(answer))
    monkeypatch.setattr(sys, "stderr", seen)
    return seen


@pytest.mark.parametrize("answer", ["y\n", "YES\n"])
def test_a_yes_at_the_terminal_confirms_exactly_the_shown_call(
    answer: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen, door = _at_terminal(monkeypatch, answer), _door()
    assert tools_cli.main(RUN, transport=door) == 0
    (first, second) = door.calls
    assert first[:2] == second[:2]
    assert first[2] is not None and second[2] is not None
    assert "arbora-plan-ref" not in first[2] and second[2]["arbora-plan-ref"] == PLAN
    assert first[2]["idempotency-key"] == second[2]["idempotency-key"]
    asked = seen.getvalue()
    assert "m/tool/alpha" in asked and "changes something" in asked
    assert "\\u202e" in asked and "\u202e" not in asked
    assert json.loads(capsys.readouterr().out) == {"done": True}


@pytest.mark.parametrize("answer", ["n\n", "\n", "", "yes please\n"])
def test_any_other_answer_runs_nothing(
    answer: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen, door = _at_terminal(monkeypatch, answer), _door()
    assert tools_cli.main(RUN, transport=door) == 1
    assert len(door.calls) == 1
    assert "Nothing has run" in seen.getvalue()


def test_without_a_terminal_it_ends_with_the_plan_and_the_way_to_confirm(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    door = _door()
    monkeypatch.setattr(sys, "stdin", io.StringIO("y\n"))
    assert tools_cli.main(RUN, transport=door) == 1
    assert len(door.calls) == 1
    printed = capsys.readouterr()
    assert printed.out == ""
    assert f"--plan {PLAN}" in printed.err and "CONFIRMATION_REQUIRED" in printed.err
    assert tools_cli.main([*RUN, "--plan", PLAN], transport=door) == 0


def test_a_call_that_needs_an_approver_says_how_it_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _at_terminal(monkeypatch, "y\n")
    door = _door(approval=True, effect="destructive")
    assert tools_cli.main(RUN, transport=door) == 1
    text = seen.getvalue()
    assert "can not be undone" in text and "action_approval:1" in text
    assert "After an approver has agreed, run" in text and f"--plan {PLAN}" in text


def test_a_refusal_without_a_plan_asks_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _at_terminal(monkeypatch, "y\n")
    door = StubTransport(errors={"fleet.call": _held("POLICY_DENIED")})
    assert tools_cli.main(RUN, transport=door) == 1
    assert len(door.calls) == 1 and "Run it?" not in seen.getvalue()
