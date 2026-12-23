"""A person's decision about an approval is a confirmation itself (ARBORA-OPS-R867.10)."""

from __future__ import annotations

import time
from dataclasses import fields
from typing import Any

import pytest
from test_approval_clients import session
from test_invoke_contract import caller as made_caller
from test_invoke_contract import operation, run, setup_services

from arbora.api.invoke.attended import person_decides
from arbora.api.invoke.autonomy import Verdict
from arbora.api.invoke.standing_authorization import (
    StandingAuthorizationError,
    load_standing_authorizations,
)
from arbora.api.invoke.steps import AnonymousCaller
from arbora.api.ops.registry_factory import get_registry
from arbora.run_origin import RunOriginRegistry

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.10")

DECIDE = "approvals.decide"
PAGE = {"client": "page", "principal_kind": "human", "own_request": True}


def _answer(
    monkeypatch: pytest.MonkeyPatch,
    facts: dict[str, Any],
    *,
    op_id: str = DECIDE,
    cause: str | None = "uncalibrated",
    clients: tuple[str, ...] = ("page",),
) -> tuple[Any, list[dict[str, Any]]]:
    async def verdict(*_: Any) -> str:
        if cause == "unreadable":
            raise RuntimeError("no verdict")
        return Verdict("require_confirmation", cause)

    services, runtime, audit, *_ = setup_services(operation(id=op_id), autonomy=verdict)

    async def done() -> dict[str, Any]:
        return {"value": 1}

    runtime.on_dispatch = done
    monkeypatch.setattr(services.config, "auth_approval_clients", list(clients))
    caller = made_caller(**{**PAGE, **facts})
    answer = run(services, supplied=caller, op_id=op_id, idempotency_key="one")
    return answer, audit.events


def test_a_person_on_the_approval_page_decides_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answer, events = _answer(monkeypatch, {})
    assert answer.code == "OK"
    assert [each["confirmed_by"] for each in events] == ["person", "person"]


def test_a_fresh_second_factor_counts_like_the_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = int(time.time() * 1000)
    facts = {"client": "", "mfa_at_ms": now, "credential_kind": "session"}
    assert _answer(monkeypatch, facts, clients=())[0].code == "OK"


@pytest.mark.parametrize(
    "facts",
    [
        {"client": "agent-app"},
        {"client": ""},
        {"principal_kind": "service"},
        {"delegated": True},
        # A step of a plan, of a schedule or of another operation is nobody's own request.
        {"own_request": False},
    ],
)
def test_nobody_else_skips_the_confirmation(
    monkeypatch: pytest.MonkeyPatch, facts: dict[str, Any]
) -> None:
    answer, events = _answer(monkeypatch, facts)
    assert answer.code == "CONFIRMATION_REQUIRED"
    assert not any("confirmed_by" in each for each in events)


def test_an_agent_run_under_the_persons_login_does_not_skip_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = session("page")
    with RunOriginRegistry().agent_run_origin_scope(page, "web", "run"):
        assert _answer(monkeypatch, {})[0].code == "CONFIRMATION_REQUIRED"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"clients": ()}, "CONFIRMATION_REQUIRED"),
        ({"cause": None}, "CONFIRMATION_REQUIRED"),
        ({"cause": "another"}, "CONFIRMATION_REQUIRED"),
        ({"cause": "unreadable"}, "UNAVAILABLE"),
        ({"op_id": "approvals.digest.send"}, "CONFIRMATION_REQUIRED"),
    ],
)
def test_only_this_hold_of_this_operation_is_lifted(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], code: str
) -> None:
    assert _answer(monkeypatch, {}, **change)[0].code == code


@pytest.mark.parametrize(
    ("admission", "own", "counts"),
    [("page", True, True), ("secret", True, False), ("page", False, False)],
)
def test_without_sign_in_the_local_page_stands_for_the_person(
    admission: str, own: bool, counts: bool
) -> None:
    known = made_caller()
    names = [each.name for each in fields(AnonymousCaller)]
    facts = {name: getattr(known, name) for name in names}
    facts = {**facts, "own_request": own, "admission": admission}
    assert person_decides(DECIDE, AnonymousCaller(**facts), None) is counts


def test_a_decision_cannot_be_granted_to_a_caller(tmp_path: Any) -> None:
    path = tmp_path / "standing.json"
    row = '{"id": "x", "op": "approvals.decide", "principal": "svc-one"}'
    path.write_text(f'{{"authorizations": [{row}]}}', encoding="utf-8")
    with pytest.raises(StandingAuthorizationError, match="a person's decision"):
        load_standing_authorizations(get_registry(), path=path)
