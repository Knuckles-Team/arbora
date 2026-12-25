"""A running call goes on while its own admission holds (ARBORA-FLEET-R101.26)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from mcp.types import CallToolResult

from arbora.api.errors import FleetRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.registry import Effect
from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.configured_fleet import ConfiguredView
from arbora.fleet.gateway_ops import (
    FleetGateway,
    current_tool_for_ops,
    oauth_delegated_call_for_mux,
    tool_for_multiplexer_ops,
)
from arbora.fleet.server_registry import ServerRegistration, install_registry_view
from arbora.fleet.settled_effects import settle_effects
from arbora.fleet.unsent import AdmissionChanged, Why, unsent
from arbora.security.actor_context import current_actor
from tests.fleet.catalog_fixture import multiplexer_from_fixture

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.26")

ONE = {"url": "http://one-mcp:8000/mcp", "transport": "streamable-http"}
TWO = {"url": "http://two-mcp:8000/mcp", "transport": "streamable-http"}
READ = CatalogItem(
    id="fleet:tool:one/read",
    kind="tool",
    name="read",
    description="Read it.",
    server="one",
    annotations={"readOnlyHint": True},
)


@pytest.fixture(autouse=True)
def _clean_view() -> Any:
    yield
    install_registry_view(None)


def _registration(url: str = ONE["url"], **fields: Any) -> ServerRegistration:
    body = {"name": "one", **ONE, "url": url, "kind": "connector", **fields}
    return ServerRegistration.model_validate(body)


class _Fleet:
    """One gateway over a real multiplexer whose session opens slowly."""

    def __init__(self, tmp_path: Any, monkeypatch: Any) -> None:
        self.item: CatalogItem | None = READ
        self.sent: list[str] = []
        #: What a person decided about the call; without it only a read may run.
        self.decision: Any = None
        self.while_opening: Any = lambda: None
        self.declared: Any = READ.annotations
        self.answer: Any = CallToolResult(content=[], is_error=False)
        self.view = ConfiguredView({"one": _registration()})
        self.view.replace(())
        self.view.keep_proof(_registration(), "proof")
        install_registry_view(self.view)
        settle_effects("one")
        self.mux = multiplexer_from_fixture(tmp_path / "mcp.json")
        self.mux._catalog = None
        self.mux._install({"one": dict(ONE)})

        async def opened(*_args: Any) -> Any:
            self.while_opening()
            return self

        monkeypatch.setattr(self.mux.transport, "_open_one_session", opened)
        monkeypatch.setattr(
            "arbora.security.session.use_session", lambda _session: nullcontext()
        )

    async def list_tools(self, **_kwargs: Any) -> Any:
        tool = SimpleNamespace(name="read", meta={}, annotations=self.declared)
        return SimpleNamespace(tools=[tool], next_cursor=None, nextCursor=None)

    async def call_tool(self, name: str, _arguments: Any, **_kwargs: Any) -> Any:
        self.sent.append(name)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer

    async def call(self, approved: Effect = Effect.READ) -> Any:
        async def tool(*_args: Any) -> CatalogItem | None:
            return self.item

        async def admits(*_args: Any) -> bool:
            return True

        async def admitted(_caller: Any, *args: Any) -> CatalogItem | None:
            return await tool(*args)

        ops = SimpleNamespace(admitted_tool=admitted, current_tool=tool)
        gateway = FleetGateway(
            tool_for=tool_for_multiplexer_ops(ops),
            current_tool=current_tool_for_ops(ops),
            policy_check=admits,
            delegated_call=oauth_delegated_call_for_mux(self.mux),
            confirming_tools=self.mux.fleet.confirming_tools,
        )
        actor = current_actor()
        caller = SimpleNamespace(
            effective_scopes=frozenset({"mcp:delegate", "files:read"}),
            session=SimpleNamespace(actor=actor),
            principal=actor.actor_id,
            tenant=actor.tenant_id,
            direct=True,
        )
        return await gateway.call(
            caller,
            "one",
            "read",
            {},
            expected_effect=approved,
            fleet_decision=self.decision,
        )


@pytest.fixture
def fleet(tmp_path: Any, monkeypatch: Any) -> _Fleet:
    return _Fleet(tmp_path, monkeypatch)


@pytest.mark.usefixtures("stdio_fleet_authority")
async def test_a_call_goes_on_when_only_other_servers_changed(fleet) -> None:
    def others_change() -> None:
        fleet.mux._install({"one": dict(ONE), "two": dict(TWO)})
        fleet.mux._install({"one": dict(ONE), "two": {**TWO, "timeout": 5}})
        fleet.mux._install({"one": dict(ONE)})

    fleet.while_opening = others_change
    await fleet.call()
    assert fleet.sent == ["read"]


def _address(fleet: _Fleet) -> None:
    moved = "http://moved-mcp:8000/mcp"
    fleet.view.configured["one"] = _registration(moved)
    fleet.view.replace(())
    fleet.view.keep_proof(_registration(moved), "proof")


def _switched_off(fleet: _Fleet) -> None:
    fleet.view.put(_registration(desired="disabled"))


def _effect(fleet: _Fleet) -> None:
    fleet.item = replace(READ, annotations={"destructiveHint": True})


def _scopes(fleet: _Fleet) -> None:
    fleet.item = replace(READ, required_scopes=frozenset({"files:read"}))


def _held(fleet: _Fleet) -> None:
    fleet.item = None


def _approval(fleet: _Fleet) -> None:
    fleet.item = replace(READ, details={"attended_only": True})


def _credential(fleet: _Fleet) -> None:
    fleet.item = replace(
        READ,
        credential_mode="service",
        executor_scopes=frozenset({"files:all"}),
        subject_id="component:one",
    )


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (_address, "address"),
        (_switched_off, "the server"),
        (_effect, "declared effect"),
        (_scopes, "required scopes"),
        (_held, "held"),
        (_approval, "approval rule"),
        (_credential, "credential rule"),
        (lambda fleet: fleet.view.drop_proof("one"), "proven release"),
        (
            lambda fleet: fleet.view.take_out(
                _registration(), "RELEASE_DIGEST_MISMATCH"
            ),
            "the server",
        ),
    ],
)
@pytest.mark.usefixtures("stdio_fleet_authority")
async def test_a_call_is_refused_when_its_own_admission_changed(
    fleet, change: Any, reason: str
) -> None:
    fleet.while_opening = lambda: change(fleet)
    with pytest.raises(OperationRefused) as refused:
        await fleet.call()
    assert fleet.sent == []
    assert refused.value.code == "UNAVAILABLE"
    told = refused.value.details
    assert told["reason"] == "changed_since_it_was_admitted"
    assert "Nothing was sent" in told["next_step"]
    assert reason in told["next_step"]


@pytest.mark.parametrize(
    ("proven", "sent"),
    [
        (READ, ["read"]),
        (replace(READ, annotations={"destructiveHint": True}), []),
        # The caller holds the first scope and not the second; both came after the
        # admission, so the call is refused and the person starts it again.
        (replace(READ, required_scopes=frozenset({"files:read"})), []),
        (replace(READ, required_scopes=frozenset({"files:admin"})), []),
    ],
)
@pytest.mark.usefixtures("stdio_fleet_authority")
async def test_a_waiting_call_goes_on_when_the_proof_only_confirms_it(
    fleet, proven: CatalogItem, sent: list[str]
) -> None:
    fleet.view.drop_proof("one")
    fleet.view.served["one"] = "proof"  # it was read, and not proven yet
    fleet.view.unasked = {"one": frozenset({"read"})}
    fleet.item = replace(READ, details={"release": "unproven", "attended_only": False})

    def proof_arrives() -> None:
        fleet.view.keep_proof(_registration(), "proof")
        fleet.item = proven

    fleet.while_opening = proof_arrives
    with nullcontext() if sent else pytest.raises(OperationRefused):
        await fleet.call()
    assert fleet.sent == sent


@pytest.mark.parametrize("changes", ["before the call", "while it waits"])
@pytest.mark.parametrize(
    ("approved", "now", "sent"),
    [
        (Effect.DESTRUCTIVE, "read", ["read"]),
        (Effect.DESTRUCTIVE, "write", ["read"]),
        (Effect.WRITE, "destructive", []),
        (Effect.DESTRUCTIVE, "admin", []),
    ],
)
@pytest.mark.usefixtures("stdio_fleet_authority")
async def test_an_approval_covers_a_milder_effect_and_no_stricter_one(
    fleet, approved: Effect, now: str, sent: list[str], changes: str
) -> None:
    """The connector declares another effect to the person than when they approved."""

    def declares() -> None:
        fleet.item = replace(READ, effect_override=now)

    fleet.decision = object()
    fleet.item = replace(READ, effect_override=approved.value)
    if changes == "while it waits":
        fleet.while_opening = declares
    else:
        declares()
    refused = pytest.raises(OperationRefused)
    with nullcontext() if sent else refused:
        await fleet.call(approved)
    assert fleet.sent == sent


@pytest.mark.usefixtures("stdio_fleet_authority")
async def test_a_changed_entry_of_the_same_server_is_refused(fleet) -> None:
    fleet.while_opening = lambda: fleet.mux._install({"one": {**ONE, "timeout": 5}})
    with pytest.raises(OperationRefused):
        await fleet.call()
    assert fleet.sent == []


@pytest.mark.parametrize(
    ("failure", "declared", "expected"),
    [
        (ConnectionResetError("gone"), {"readOnlyHint": True}, "UNAVAILABLE"),
        (ConnectionResetError("gone"), {"destructiveHint": True}, "INDETERMINATE"),
        (ConnectionResetError("gone"), {"destructiveHint": False}, "INDETERMINATE"),
        (ConnectionResetError("gone"), None, "INDETERMINATE"),
        (TimeoutError(), {"destructiveHint": True}, "TIMEOUT"),
    ],
    ids=["read", "destroys", "writes", "undeclared", "time"],
)
@pytest.mark.spec("ARBORA-FLEET-R103.6")
@pytest.mark.usefixtures("stdio_fleet_authority")
async def test_a_dispatched_call_is_never_repeated(
    fleet, failure, declared, expected
) -> None:
    fleet.answer, fleet.declared = failure, declared
    with pytest.raises(FleetRefusal) as refused:
        await fleet.call()
    assert fleet.sent == ["read"]
    assert refused.value.code == expected


@contextmanager
def _stopped_after_the_first_try() -> Iterator[None]:
    """The stop never says that nothing was sent."""
    with pytest.raises(AdmissionChanged) as stopped:
        yield
    assert stopped.value.why is Why.NOT_REPEATED
    told = unsent(str(stopped.value), stopped.value.why)
    assert "nothing was sent" not in f"{told.content} {told.told()}".lower()


@pytest.mark.parametrize("off", [False, True])
async def test_a_repeated_read_asks_again_before_its_second_send(off: bool) -> None:
    from contextlib import AsyncExitStack

    from arbora.api.domain.fleet.plan_confirmation import PlanConfirmations
    from arbora.core.settings import RuntimeConfig
    from arbora.fleet.child_resilience import ChildRuntime
    from arbora.fleet.gateway_ops import _ADMISSION
    from arbora.fleet.proxied_calls import _as_its_try, _asked_at_each_send

    sent: list[str] = []
    tries: list[str] = []

    class Session:
        async def call_tool(self, name: str, _arguments: Any) -> str:
            sent.append(name)
            if len(sent) == 1:
                raise ConnectionResetError("gone")
            return "answer"

    async def connect(_stack: AsyncExitStack) -> Any:
        return [Session()], []

    async def still_allowed() -> str:
        return "the server" if off and sent else ""

    runtime = ChildRuntime(
        "one",
        {},
        connect=connect,
        confirmations=PlanConfirmations(),
        config=RuntimeConfig(),
    )
    await runtime.start()
    token = _ADMISSION.set(still_allowed)
    try:
        asked = _asked_at_each_send(None, tries)
        with _stopped_after_the_first_try() if off else nullcontext():
            await _as_its_try(runtime.call_tool("read", {}, preflight=asked), tries)
    finally:
        _ADMISSION.reset(token)
        await runtime.aclose()
    assert sent == ["read"] * (1 if off else 2)


@pytest.mark.parametrize("off", [False, True])
async def test_a_repeated_task_request_asks_again_before_its_second_send(
    off: bool,
) -> None:
    from fastmcp.exceptions import ToolError

    from arbora.api.domain.fleet.plan_confirmation import PlanConfirmations
    from arbora.core.settings import RuntimeConfig
    from arbora.fleet.child_resilience import ChildRuntime

    sent: list[Any] = []

    class Session:
        async def send_request(self, request: Any, _result: Any) -> str:
            sent.append(request)
            if len(sent) == 1:
                raise ConnectionResetError("gone")
            return "answer"

    async def connect(_stack: Any) -> Any:
        return [Session()], []

    async def ask() -> None:
        if off and sent:
            raise ToolError("an administrator has switched the connector off")

    options: Any = {"confirmations": PlanConfirmations(), "config": RuntimeConfig()}
    runtime = ChildRuntime("one", {}, connect=connect, **options)
    await runtime.start()
    try:
        with pytest.raises(ToolError) if off else nullcontext():
            await runtime.call_request("tasks/get", str, ask=ask)
    finally:
        await runtime.aclose()
    assert sent == ["tasks/get"] * (1 if off else 2)
