"""The readers of a connected server: who sets them, and what the status shows (ARBORA-OPS-R020.6.11)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.ingest.source_readers import SourceReaders, default_readers
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import fleet_source_readers as ops
from arbora.api.registry import Confirm, PrincipalRule
from arbora.fleet.server_registry import RegistryRefused, ServerRegistration
from tests.fleet.test_external_servers import _admin, _reg

pytestmark = pytest.mark.spec("ARBORA-OPS-R020.6.11")

OP = ops.operations()[0]
ADMINISTRATOR = frozenset({"mcp:delegate", "fleet:control"})


class _Runner:
    async def sources_of(self, _caller: Any, server: str) -> list[str]:
        assert server == "ext"
        return ["items", "people"]


class _Directory:
    """The engine's people: ``usr:one`` is active, ``usr:off`` disabled, others unknown."""

    reachable = True

    async def identity(
        self, _client: Any, _claims: Any, family: str, op: str, request: Any, **_: Any
    ) -> Any:
        from arbora.api.ops.identity import IdentityRefused

        assert (family, op) == ("user", "get")
        if not self.reachable:
            raise RuntimeError("the engine does not answer")
        status = {"usr:one": "active", "usr:off": "disabled"}.get(request["id"])
        if status is None:
            raise IdentityRefused("IDENTITY_NOT_FOUND")
        return {"principal_id": request["id"], "status": status}


def _context(
    registry: Any,
    principal: str,
    scopes: frozenset[str],
    config: dict[str, Any] | None = None,
) -> Any:
    admin, _mux = _admin(registry)
    readers = SourceReaders()
    readers.bind(lambda _name: config, registry.get)
    return SimpleNamespace(
        caller=SimpleNamespace(
            principal=principal, effective_scopes=scopes, engine_claims={}
        ),
        client=None,
        services={
            "server_admin": admin,
            "source_readers": readers,
            "ingest_runner": _Runner(),
            "identity_admin": _Directory(),
        },
    )


async def _set(context: Any, *readers: str, replaces: Any = None) -> Any:
    now = replaces or context.services["source_readers"]("ext")
    params = ops.FleetSetReadersParams(name="ext", readers=readers, replaces=now)
    done = await ops.handle_fleet_server_set_readers(context, params.model_dump(), OP)
    return done["value"]


def test_only_a_person_with_a_confirmed_plan_sets_readers() -> None:
    assert (
        OP.confirm is Confirm.PLAN and OP.principals is PrincipalRule.HUMAN_UNDELEGATED
    )


@pytest.mark.asyncio
async def test_an_administrator_sets_readers_and_gets_the_exact_calls_to_send_again(
    registry: Any,
) -> None:
    registry.register(_reg(), actor="agent:start")
    context = _context(registry, "usr:admin", ADMINISTRATOR)
    done = await _set(context, "group:finance", "usr:one")
    assert done["readers"] == ["group:finance", "usr:one"]
    assert done["send_again"] == [
        {
            "op": "ingest.sources.sync",
            "params": {"source_id": f"ext/{source}", "mode": "full"},
        }
        for source in ("items", "people")
    ]
    readers_of = context.services["source_readers"]
    assert readers_of("ext") == ("group:finance", "usr:one")
    # Only the readers changed; who connected the server stays.
    assert registry.get("ext").connected_by == "agent:start"
    with pytest.raises(OperationRefused) as refused:
        await _set(context, "everybody", replaces=("idm:administrator",))
    assert refused.value.code == "CONFLICT"


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", ["usr:one", "usr:off", "usr:gone"])
async def test_an_administrator_never_opens_the_server_of_a_person(
    registry: Any, owner: str
) -> None:
    """Else one could disable an account and then read that person's mailbox."""
    registry.register(_reg(), actor="usr:one")
    context = _context(
        registry, "usr:admin", ADMINISTRATOR, {"credential_owner": owner}
    )
    with pytest.raises(OperationRefused) as refused:
        await _set(context, "usr:admin")
    assert refused.value.code == "POLICY_DENIED"
    assert registry.get("ext").readers == ()


@pytest.mark.asyncio
async def test_the_owner_may_set_them_and_nobody_else_without_the_right(
    registry: Any,
) -> None:
    registry.register(_reg(), actor="usr:one")
    person = frozenset({"mcp:delegate"})
    assert (await _set(_context(registry, "usr:one", person), "everybody"))["readers"]
    with pytest.raises(OperationRefused) as refused:
        await _set(_context(registry, "usr:two", person), "usr:two")
    assert refused.value.code == "SCOPE_REQUIRED"
    assert registry.get("ext").readers == ("everybody",)
    # The credential's owner owns the server, not the one who connected it.
    borrowed = _context(registry, "usr:one", person, {"credential_owner": "usr:two"})
    with pytest.raises(OperationRefused):
        await _set(borrowed, "usr:one")


@pytest.mark.asyncio
async def test_a_record_changed_by_another_process_is_not_overwritten(
    registry: Any,
) -> None:
    """The view in memory still shows the old readers; the engine's record decides."""
    old = registry.register(_reg(), actor="agent:start")
    context = _context(registry, "usr:admin", ADMINISTRATOR)
    context.services["source_readers"].bind(lambda _name: None, lambda _name: old)
    registry.set_readers("ext", ("usr:two",), revision=old.revision, actor="usr:two")
    with pytest.raises(OperationRefused) as refused:
        await _set(context, "everybody")
    assert refused.value.code == "CONFLICT"
    with pytest.raises(RegistryRefused):
        registry.set_readers("ext", ("everybody",), revision=old.revision, actor="x")
    assert registry.get("ext").readers == ("usr:two",)


def test_a_server_registered_again_belongs_to_the_new_person(registry: Any) -> None:
    """It brings its own credential, so the old readers do not carry over."""
    first = registry.register(_reg(), actor="usr:one")
    registry.set_readers(
        "ext", ("everybody",), revision=first.revision, actor="usr:one"
    )
    registry.set_desired("ext", "removed", actor="usr:one")
    again = registry.register(_reg(), actor="usr:two")
    assert (again.connected_by, again.readers) == ("usr:two", ())
    assert default_readers(None, again) == ("usr:two",)


def test_a_new_server_belongs_to_the_person_who_connected_it(registry: Any) -> None:
    registry.register(_reg(), actor="usr:one")
    assert default_readers(None, registry.get("ext")) == ("usr:one",)
    unattended = registry.get("ext").model_copy(update={"connected_by": "agent:start"})
    assert default_readers(None, unattended) == ("idm:administrator",)


def test_a_stored_record_without_readers_is_for_the_administrators() -> None:
    stored = _reg().model_dump(mode="json")
    del stored["readers"], stored["connected_by"]
    record = ServerRegistration.model_validate(stored)
    assert record.readers == () and record.connected_by == ""
    assert default_readers(None, record) == ("idm:administrator",)


@pytest.mark.asyncio
async def test_the_status_names_readers_without_an_account_to_administrators_only(
    registry: Any,
) -> None:
    registry.register(_reg(), actor="usr:one")
    registry.set_readers(
        "ext",
        ("usr:one", "usr:off", "usr:gone", "idm:editor"),
        revision=registry.get("ext").revision,
        actor="usr:admin",
    )
    status = {"children": {"ext": {"state": "connected"}}}
    context = _context(registry, "usr:admin", ADMINISTRATOR)
    shown = (await ops.with_source_readers(context, status))["source_readers"]["ext"]
    assert shown["missing_readers"] == ["usr:off", "usr:gone"]
    assert "disable or remove" in shown["hint"]
    # A server that starts at its first use has readers too, before it runs.
    waits = {"children": {}, "release_proofs": {"ext": {"state": "unproven"}}}
    idle = (await ops.with_source_readers(context, waits))["source_readers"]
    assert idle["ext"]["readers"] == shown["readers"]
    asked = await ops.with_source_readers(context, waits, ("other",))
    assert asked["source_readers"] == {}
    # A directory that does not answer is said, and nobody is called missing.
    context.services["identity_admin"].reachable = False
    shown = (await ops.with_source_readers(context, status))["source_readers"]["ext"]
    assert shown["missing_readers"] == "not known"
    other = _context(registry, "usr:two", frozenset({"mcp:discover"}))
    assert await ops.with_source_readers(other, status) == status
