"""A connector unknown to the code lives its whole life without a code change.

ARBORA-FLEET-R125. The fixture connector below is named nowhere in ``arbora/``. It is
onboarded through the real onboarding pass (``FleetOnboarding.onboard``), served through
the real capability binder and the real fleet-call dispatch, upgraded, broken by a
refused release, rolled back, and removed, while a second connector keeps serving the
whole time.

What is real: the onboarding pass, the declaration capture, the admission record, the
capability binder, the typed refusal, the fleet-call dispatch and its effect gate.
What is replaced, as in ``test_connect_contract.py``: the engine-bound steps (pack
import, contract registration, catalog write) and the child MCP session, which is a
recording gateway. The engine import is a double because this host has no engine.

SWITCH TO the served registration and removal operations of the external-server work
when they land: ``register`` below calls ``FleetOnboarding.onboard`` (the existing entry
point) and ``remove`` calls ``Declarations.forget``; both are one line each.
"""

from __future__ import annotations

import hashlib
import json
import types
from typing import Any

import pytest

from arbora.api.domain.fleet.fleet_tool_call import call_capability
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.registry import Effect
from arbora.fleet.declarations import Declarations
from arbora.fleet.onboarding_capture import FleetEndpoint
from tests._fleet_door import with_fleet_door
from tests.fleet.test_connect_contract import RecordingOnboarding

CAPABILITY = "web.extract"  # a defined read: a provider's priority may order it
STABLE = FleetEndpoint("stable-fixture-mcp", "http://stable.invalid/mcp")
LATE = FleetEndpoint("late-fixture-mcp", "http://late.invalid/mcp")


def _entry(uri: str, body: bytes, offset: int) -> types.SimpleNamespace:
    from medulla.generated.connector_pack import PackEntryKind

    return types.SimpleNamespace(
        kind=PackEntryKind.RESOURCE,
        name=uri,
        uri=uri,
        body=types.SimpleNamespace(
            offset=offset, length=len(body), sha256=hashlib.sha256(body).hexdigest()
        ),
    )


def pack_of(connector: str, declaration: Any) -> types.SimpleNamespace:
    """A captured pack whose ``connector://resources`` carries ``declaration``."""
    raw = (
        declaration
        if isinstance(declaration, bytes)
        else json.dumps(declaration).encode()
    )
    return types.SimpleNamespace(
        connector=connector,
        archive=types.SimpleNamespace(
            server=None, data=raw, entries=(_entry("connector://resources", raw, 0),)
        ),
    )


def declared(tool: str, **extra: Any) -> dict[str, Any]:
    entry = {"id": CAPABILITY, "tool": tool, "arguments": {"query": "q"}, **extra}
    return {"capabilities": [entry]}


class Host:
    """One running host: the onboarding pass, the declarations, and the fleet gateway."""

    def __init__(self) -> None:
        self.packs: dict[str, list[Any]] = {}
        self.imports: list[tuple[str, int]] = []
        self.refuse: set[str] = set()
        self.revision = 0
        self.declarations = Declarations()
        self.dispatched: list[tuple[str, str, dict[str, Any]]] = []
        self.onboarding = self._build()

    def _build(self) -> RecordingOnboarding:
        from arbora import semantic_provisioning
        from arbora.access.action_policy import ActionPolicies

        host = self

        async def capture(endpoint: FleetEndpoint, *, auth: Any) -> Any:
            return host.packs[endpoint.name].pop(0)

        async def import_pack(*_a: Any, **kw: Any) -> Any:
            name = kw["pack"].connector
            if name in host.refuse:
                raise RuntimeError(f"the engine refused the release of {name}")
            host.revision += 1
            host.imports.append((name, host.revision))
            return types.SimpleNamespace(
                result="committed",
                pack_digest="sha256:"
                + hashlib.sha256(str(host.revision).encode()).hexdigest(),
                binding_revision=host.revision,
            )

        self._import = import_pack
        self._semantic = semantic_provisioning
        engine = types.SimpleNamespace(
            graph_compute=types.SimpleNamespace(
                for_graph=lambda name: types.SimpleNamespace(async_client=object())
            )
        )
        return RecordingOnboarding(
            engine=engine,
            session=types.SimpleNamespace(graph="g"),
            declarations=self.declarations,
            action_policies=ActionPolicies(),
            capture=capture,
        )

    async def register(self, endpoint: FleetEndpoint, pack: Any) -> None:
        """Onboard one release. SWITCH TO the served registration operation."""
        self.packs.setdefault(endpoint.name, []).append(pack)
        self._semantic.import_attested_pack = self._import
        await self.onboarding.onboard(endpoint, auth=None)

    def remove(self, endpoint: FleetEndpoint) -> None:
        """Remove one connector. SWITCH TO the served removal operation."""
        self.declarations.forget(endpoint.name)

    def context(self) -> Any:
        host = self

        class Gateway:
            async def effect(self, _op: Any, _params: Any, _caller: Any) -> Any:
                return types.SimpleNamespace(effect=Effect.READ)

            async def call(
                self, _caller: Any, server: str, tool: str, args: Any, **_k: Any
            ) -> Any:
                host.dispatched.append((server, tool, dict(args)))
                return {"served_by": server}

        context = types.SimpleNamespace(
            services={
                "fleet_declarations": self.declarations,
                "fleet_gateway": Gateway(),
            },
            caller=types.SimpleNamespace(tenant="t1"),
            service_identity=None,
            owner=None,
            registry_digest="d",
        )
        return with_fleet_door(context)

    async def lookup(self, exclude: tuple[str, ...] = ()) -> tuple[str, str]:
        """One capability call: the server that answered and the tool dispatched."""
        binding, _ = await call_capability(
            self.context(), CAPABILITY, {"query": "x"}, read_only=True, exclude=exclude
        )
        return binding.server, binding.tool


@pytest.fixture(autouse=True)
def _restore_import(monkeypatch: pytest.MonkeyPatch) -> None:
    from arbora import semantic_provisioning

    monkeypatch.setattr(
        semantic_provisioning,
        "import_attested_pack",
        semantic_provisioning.import_attested_pack,
    )


@pytest.mark.spec("ARBORA-FLEET-R125")
@pytest.mark.asyncio
async def test_an_unknown_connector_lives_its_whole_life_beside_a_second_one() -> None:
    host = Host()
    # The second connector is serving before the fixture exists.
    await host.register(
        STABLE, pack_of(STABLE.name, declared("stable_lookup", priority=5))
    )
    assert await host.lookup() == (STABLE.name, "stable_lookup")

    # register: the fixture is admitted and, by priority, becomes the best provider.
    await host.register(
        LATE, pack_of(LATE.name, declared("late_lookup_v1", priority=1))
    )
    assert await host.lookup() == (LATE.name, "late_lookup_v1")
    assert host.dispatched[-1] == (LATE.name, "late_lookup_v1", {"q": "x"})
    assert host.onboarding.surfaces[LATE.name]["onboarding_state"] == "onboarded"

    # upgrade: a new release changes the tool the capability binds to.
    await host.register(
        LATE, pack_of(LATE.name, declared("late_lookup_v2", priority=1))
    )
    assert await host.lookup() == (LATE.name, "late_lookup_v2")

    # broken release: the engine refuses it. Only the fixture is marked, the last good
    # declaration keeps serving, and the other connector is untouched.
    host.refuse.add(LATE.name)
    with pytest.raises(RuntimeError):
        await host.register(
            LATE, pack_of(LATE.name, declared("late_lookup_v3_broken", priority=1))
        )
    assert host.onboarding.surfaces[LATE.name]["onboarding_state"] != "onboarded"
    assert await host.lookup() == (LATE.name, "late_lookup_v2")
    assert await host.lookup(exclude=(LATE.name,)) == (STABLE.name, "stable_lookup")
    assert host.onboarding.surfaces[STABLE.name]["onboarding_state"] == "onboarded"

    # rollback: the previous release is published again and the engine admits it.
    host.refuse.clear()
    await host.register(
        LATE, pack_of(LATE.name, declared("late_lookup_v1", priority=1))
    )
    assert await host.lookup() == (LATE.name, "late_lookup_v1")

    # an admitted release whose declaration is unreadable leaves the fixture with no
    # declaration: a typed answer for it, the same service from the other connector.
    await host.register(LATE, pack_of(LATE.name, b"{not json"))
    assert await host.lookup() == (STABLE.name, "stable_lookup")
    unreadable = host.declarations.declaration_of(LATE.name)
    assert unreadable is None

    # restore, then remove: nothing of the fixture remains and the second connector
    # still serves; a capability only the fixture provided is the typed refusal.
    await host.register(
        LATE, pack_of(LATE.name, declared("late_lookup_v1", priority=1))
    )
    host.remove(LATE)
    assert host.declarations.deployed_pack(LATE.name) is None
    assert await host.lookup() == (STABLE.name, "stable_lookup")
    host.remove(STABLE)
    with pytest.raises(OperationRefused) as refused:
        await host.lookup()
    assert refused.value.code == "CAPABILITY_UNAVAILABLE"
    assert refused.value.details["reason"] == "NO_DECLARATIONS_CAPTURED"


@pytest.mark.spec("ARBORA-FLEET-R125")
@pytest.mark.asyncio
async def test_a_declaration_is_not_served_before_the_engine_admits_the_release() -> (
    None
):
    host = Host()
    host.refuse.add(LATE.name)
    with pytest.raises(RuntimeError):
        await host.register(LATE, pack_of(LATE.name, declared("late_lookup_v1")))
    # nothing was captured for a connector whose first release was refused
    assert host.declarations.declaration_of(LATE.name) is None
    with pytest.raises(OperationRefused) as refused:
        await host.lookup()
    assert refused.value.code == "CAPABILITY_UNAVAILABLE"


def test_a_resource_that_only_moved_inside_its_pack_has_not_changed() -> None:
    from arbora.fleet.connect_contract import contract_delta, contract_from_pack

    pack = pack_of(LATE.name, declared("one"))
    raw = pack.archive.data
    moved = types.SimpleNamespace(
        connector=LATE.name,
        archive=types.SimpleNamespace(
            server=None,
            data=b"before" + raw,
            entries=(_entry("connector://resources", raw, 6),),
        ),
    )
    first, second, other = (
        contract_from_pack(LATE.name, found, observed_at_ms=1)
        for found in (pack, moved, pack_of(LATE.name, declared("two")))
    )
    assert not contract_delta(first, second)
    assert contract_delta(first, other)
