"""A person's own act counts only over the client of their page (ARBORA-OPS-R918.27)."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any

import pytest
from test_invoke_contract import caller, operation, run, setup_services

from arbora.access.approval_clients import approval_clients
from arbora.api.errors import ArboraErrorCode, _projected_details
from arbora.api.http.auth import AmbientHTTPAuthenticator
from arbora.api.invoke.attended import ATTENDED_OPERATIONS, with_own_client
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import AGENT_RUN, RunOriginRegistry, asked_over
from arbora.security.actor_context import ActorContext, ActorType
from arbora.security.operation_result import OpError
from arbora.security.proposer import client_of
from arbora.security.session import GraphSession, use_session

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.27")

TOGGLE = "fleet.tools.toggle"


def session(client: str = "") -> GraphSession:
    actor = ActorContext(
        actor_id="sub-ann",
        actor_type=ActorType.HUMAN,
        tenant_id="t1",
        authenticated=True,
        roles=("kg:read",),
        asked_through=client,
    )
    return GraphSession(
        actor=actor,
        tenant="t1",
        scopes=frozenset({"kg:read"}),
        audience="arbora",
        policy_version="1",
    )


@pytest.mark.parametrize(
    ("claims", "client"),
    [
        ({"azp": "page"}, "page"),
        ({"azp": "page", "client_id": "page"}, "page"),
        ({"azp": "page", "client_id": "agent-app"}, ""),
        ({"client_id": "page"}, ""),
        ({"cid": "page"}, ""),
        ({"azp": ["page"]}, ""),
        ({"azp": "page", "act": {"sub": "agent"}}, ""),
        ({}, ""),
    ],
)
def test_only_a_plain_token_names_its_client(
    claims: dict[str, Any], client: str
) -> None:
    assert client_of({"sub": "sub-ann", **claims}) == client


async def test_each_request_carries_the_client_of_its_own_token() -> None:
    """The same person, over two clients, at the same time."""

    async def verified(request: Any) -> GraphSession:
        await asyncio.sleep(0)
        return session(request.client_name)

    async def who(client: str) -> str:
        request: Any = SimpleNamespace(
            scope={},
            cookies={},
            client_name=client,
            headers=SimpleNamespace(
                get=lambda *_: "", getlist=lambda _: ["Bearer token"]
            ),
        )
        authority = AmbientHTTPAuthenticator(session_for_request=verified)
        return (await authority.authenticate(request)).client

    names = ["page", "agent-app", "", "page"]
    assert await asyncio.gather(*map(who, names)) == names


def test_what_an_agent_run_asks_for_never_carries_the_client_of_the_page() -> None:
    page = session("page")
    assert (asked_over(page), asked_over(session())) == ("page", "")
    with (
        use_session(page),
        RunOriginRegistry().agent_run_origin_scope(page, "web", "run"),
    ):
        assert asked_over(page) == AGENT_RUN
        inside = with_own_client(
            "approvals.decide", caller(client="page"), nested=False
        )
        assert inside.client == ""


@pytest.mark.parametrize(
    ("op_id", "nested", "client"),
    [
        ("approvals.decide", False, "page"),
        (TOGGLE, False, "page"),
        # Nothing that calls another operation passes the client on.
        ("approvals.decide", True, ""),
        ("commands.execute", False, ""),
        ("fleet.call", False, ""),
    ],
)
def test_only_the_asked_operation_sees_the_client(
    op_id: str, nested: bool, client: str
) -> None:
    assert with_own_client(op_id, caller(client="page"), nested=nested).client == client


#: A second factor entered just now; the test fills in the time when it runs.
NOW = -1


def _entered(facts: dict[str, Any]) -> dict[str, Any]:
    now = int(time.time() * 1000)
    return {name: now if value == NOW else value for name, value in facts.items()}


@pytest.mark.parametrize(
    ("clients", "facts", "allowed"),
    [
        (["page"], {"client": "page"}, True),
        (["page"], {"client": "agent-app"}, False),
        (["page"], {}, False),
        (["page"], {"mfa_at_ms": NOW}, True),
        ([], {"client": "page"}, False),
        ([], {"mfa_at_ms": 1}, False),
        ([], {"mfa_at_ms": NOW}, True),
    ],
)
def test_a_change_of_what_is_trusted_is_a_persons_own_act(
    monkeypatch: pytest.MonkeyPatch,
    clients: list[str],
    facts: dict[str, Any],
    allowed: bool,
) -> None:
    services, runtime, *_ = setup_services(operation(id=TOGGLE))
    monkeypatch.setattr(services.config, "auth_approval_clients", clients)
    answer = run(services, supplied=caller(**_entered(facts)), op_id=TOGGLE)
    if allowed:
        assert not (isinstance(answer, OpError) and answer.code == "POLICY_DENIED")
        return
    assert isinstance(answer, OpError) and answer.code == "POLICY_DENIED"
    assert answer.details["reason"] == "approval_client_unknown"
    assert not runtime.calls


def test_every_attended_operation_is_served() -> None:
    from arbora.api.ops.registry_factory import get_registry

    assert {op.id for op in get_registry()} >= ATTENDED_OPERATIONS


@pytest.mark.parametrize("name", ["the-host", "the-broker", ""])
def test_a_client_of_the_host_itself_stops_the_start(name: str) -> None:
    config = RuntimeConfig()
    config.auth_approval_clients = ["page", name]
    config.oidc_client_id = "the-host"
    config.identity_broker_client_id = "the-broker"
    with pytest.raises(ValueError, match="AUTH_APPROVAL_CLIENTS"):
        approval_clients(config)


def test_a_waiting_caller_reads_who_approves_and_where() -> None:
    shown = {
        "reason": "approval_client_unknown",
        "next_step": "name the client of your approval page in AUTH_APPROVAL_CLIENTS",
        "approval_id": "action_approval:plan:1",
        "approver_roles": ["operator"],
        "where": "approvals.decide, or the console approvals inbox",
        "action_class": "fleet.call:shop:erase",
    }
    code = ArboraErrorCode.APPROVAL_REQUIRED
    assert _projected_details(code, {**shown, "arguments": {"id": 7}}) == shown
    assert _projected_details(code, {"next_step": "see https://a.example/?k=1"}) == {}
