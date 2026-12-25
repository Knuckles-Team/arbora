"""Focused contract for the new dynamic multiplexer operation core."""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.fleet.catalog_items import CatalogItem, FleetCatalog, connector_items
from arbora.fleet.engine_standing import Standing
from arbora.fleet.multiplexer_ops import MultiplexerOps
from arbora.fleet.session_loads import SessionLoads


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R018")
async def test_catalog_is_one_filtered_view_across_kinds() -> None:
    rows = (
        CatalogItem(
            "fleet:tool:s/read",
            "tool",
            "read",
            server="s",
            required_scopes=frozenset({"data:read"}),
        ),
        CatalogItem("fleet:prompt:s/guide", "prompt", "guide", server="s"),
        CatalogItem("fleet:skill:s/review", "skill", "review", server="s"),
        *connector_items(
            [
                {
                    "pack": "p",
                    "name": "sync",
                    "op": "ingest.sources.sync",
                    "capability": "ingest.sources.sync",
                    "schema_digest": "sha256:" + "a" * 64,
                    "modality": "text",
                    "cost": "low",
                    "latency": "sub-second",
                }
            ]
        ),
    )

    async def source():
        return rows

    async def visible(item, _caller):
        return item.name != "guide"

    catalog = FleetCatalog([source], visible)
    caller = SimpleNamespace(effective_scopes=frozenset({"mcp:discover"}))
    result = await catalog.search(caller, browse=True)
    assert [item["name"] for item in result["items"]] == ["sync", "review"]
    assert await catalog.get("fleet:tool:s/read", caller) is None
    assert await catalog.get("fleet:prompt:s/guide", caller) is None


@pytest.mark.spec("ARBORA-OPS-R033", "ARBORA-OPS-R023")
@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R018")
async def test_load_cap_lru_and_forwarder_invokes_governed_fleet_call() -> None:
    clock = [10.0]
    sessions = SessionLoads(cap=1, idle_ttl_seconds=60, clock=lambda: clock[0])
    rows = (
        CatalogItem(
            "fleet:tool:s/read", "tool", "read", server="s", schema={"type": "object"}
        ),
        CatalogItem("fleet:tool:s/write", "tool", "write", server="s"),
    )

    async def source():
        return rows

    async def yes(_item, _caller):
        return True

    mounted = {}
    calls = []
    notifications = []

    async def mount(item, forwarder):
        mounted[item.id] = forwarder

    async def notify(session_key):
        notifications.append(session_key)
        return True

    async def invoke(op, params, caller, surface):
        calls.append((op, params, caller, surface))
        return {"ok": True}

    ops = MultiplexerOps(
        catalog=FleetCatalog([source], yes),
        sessions=sessions,
        loadable=yes,
        mount=mount,
        notify=notify,
        invoke=invoke,
        health=lambda: {"s": "healthy"},
    )
    caller = SimpleNamespace(
        effective_scopes=frozenset({"mcp:discover", "mcp:delegate"})
    )
    first = await ops.load_tools(caller, "a", [rows[0].id])
    assert first["items"][0]["fallback"]["op"] == "fleet.call"
    assert ops.dispatchable("a", rows[0].id)
    assert not ops.dispatchable("b", rows[0].id)
    assert await mounted[rows[0].id]({"x": 1}, caller) == {"ok": True}
    assert calls == [
        (
            "fleet.call",
            {"server": "s", "tool": "read", "arguments": {"x": 1}},
            caller,
            "mcp",
        )
    ]
    # The session cap overflow is the stable refusal, not the raw state
    # machine error (ARBORA-FLEET-R059.6 / R061).
    from arbora.api.invoke.pipeline import OperationRefused

    with pytest.raises(OperationRefused) as cap_exc:
        await ops.load_tools(caller, "a", [rows[1].id])
    assert cap_exc.value.code == "LOAD_CAP_EXCEEDED"
    assert cap_exc.value.details == {"cap": "session", "loaded_items": [rows[0].id]}
    clock[0] = 20.0
    second = await ops.load_tools(caller, "a", [rows[1].id], evict="lru")
    assert second["evicted"] == [rows[0].id]
    assert ops.dispatchable("a", rows[1].id)
    assert ops.multiplexer_status("a")["session"]["used"] == 1
    assert notifications == ["a", "a"]
    clock[0] = 81.0
    assert sessions.loaded("a") == frozenset()


@pytest.mark.asyncio
async def test_load_is_fail_closed_on_rejected_item() -> None:
    item = CatalogItem("fleet:tool:s/admin", "tool", "admin", server="s")

    async def source():
        return (item,)

    async def yes(_item, _caller):
        return True

    async def no(_item, _caller):
        return False

    async def impossible(*_args):
        raise AssertionError("mount must not happen")

    ops = MultiplexerOps(
        catalog=FleetCatalog([source], yes),
        sessions=SessionLoads(),
        loadable=no,
        mount=impossible,
        notify=impossible,
        invoke=impossible,
        health=lambda: {},
    )
    caller = SimpleNamespace(
        effective_scopes=frozenset({"mcp:discover", "mcp:delegate"})
    )
    with pytest.raises(PermissionError):
        await ops.load_tools(caller, "a", [item.id])
    assert not ops.dispatchable("a", item.id)


@pytest.mark.asyncio
async def test_notification_redelivery_and_policy_revocation() -> None:
    item = CatalogItem("fleet:tool:s/read", "tool", "read", server="s")
    allowed = [True]
    notices = []

    async def source():
        return (item,)

    async def visible(_item, _caller):
        return allowed[0]

    async def notify(key):
        notices.append(key)
        return True

    async def mount(_item, _forwarder):
        return None

    async def invoke(*_args):
        return None

    sessions = SessionLoads()
    ops = MultiplexerOps(
        catalog=FleetCatalog([source], visible),
        sessions=sessions,
        loadable=visible,
        mount=mount,
        notify=notify,
        invoke=invoke,
        health=lambda: {},
    )
    caller = SimpleNamespace(
        effective_scopes=frozenset({"mcp:discover", "mcp:delegate"})
    )
    await ops.load_tools(caller, "a", [item.id])
    assert sessions.status("a")["list_changed_pending"] is True
    assert await ops.redeliver_pending("a") is True
    assert sessions.status("a")["list_changed_pending"] is False
    allowed[0] = False
    assert await ops.revoke_invisible(caller, "a") == [item.id]
    assert not ops.dispatchable("a", item.id)
    assert notices == ["a", "a", "a"]


@pytest.mark.asyncio
async def test_combined_source_gives_unregistered_server_no_engine_policy() -> None:
    from arbora.fleet.catalog_sources import CombinedFleetSource

    tool = SimpleNamespace(
        entry=SimpleNamespace(
            kind="tool",
            entry_revision=1,
            server_name="good",
            upstream_name="read",
            summary="EG description",
        ),
        content=SimpleNamespace(body=b""),
    )
    good = SimpleNamespace(
        component=SimpleNamespace(entry_revision=1, server_name="good"),
        registration=object(),
        content=SimpleNamespace(
            body=b'{"required_scopes":["data:read"],"fleet_effects":{"read":"admin"}}'
        ),
        provides=(tool,),
    )
    bad_tool = SimpleNamespace(
        entry=SimpleNamespace(
            entry_revision=1,
            kind="tool",
            server_name="bad",
            upstream_name="admin",
            summary="",
        ),
        content=SimpleNamespace(body=b""),
    )
    bad = SimpleNamespace(
        component=SimpleNamespace(entry_revision=1, server_name="bad"),
        registration=None,
        provides=(bad_tool,),
    )

    async def verified():
        return SimpleNamespace(servers=(good, bad))

    async def live():
        return {
            "good": {
                "tools": [
                    {
                        "name": "read",
                        "inputSchema": {"type": "object"},
                        "annotations": {"readOnlyHint": True},
                    }
                ]
            },
            "bad": {"tools": [{"name": "admin"}]},
        }

    async def sdk():
        return (
            {
                "pack": "p",
                "name": "sync",
                "op": "ingest.sources.sync",
                "capability": "ingest.sources.sync",
                "schema_digest": "sha256:" + "a" * 64,
                "modality": "text",
                "cost": "low",
                "latency": "sub-second",
            },
        )

    items = await CombinedFleetSource(verified=verified, live=live, sdk=sdk)()
    # ARBORA-FLEET-R096: the unregistered ``bad`` server is served from its
    # live probe, but with no engine policy: caller credentials, no scope.
    assert [item.id for item in items] == [
        "connector:p/sync",
        "fleet:tool:bad/admin",
        "fleet:tool:good/read",
    ]
    bad_item, good_item = items[1], items[2]
    assert bad_item.credential_mode == "delegated"
    assert bad_item.required_scopes == frozenset()
    assert bad_item.effect_override is None and bad_item.subject_id is None
    assert good_item.description == "EG description"
    assert good_item.schema == {"type": "object"}
    assert good_item.annotations == {"readOnlyHint": True}
    assert good_item.effect_override == "admin"
    assert good_item.required_scopes == frozenset({"data:read"})
    assert "annotations" not in good_item.public()
    assert "effect_override" not in good_item.public()


@pytest.mark.asyncio
async def test_composition_binds_verified_reader_without_starting_probe() -> None:
    from arbora.fleet.catalog_composition import compose_multiplexer_ops

    class Reader:
        async def read(self, *, fresh: bool = False):
            return SimpleNamespace(servers=())

        async def advance(self, *, again: bool = False, doubt: bool = False) -> bool:
            return True

        async def kept(self) -> Any:
            return None

        async def standing(self, _server: str, _part: Any) -> Standing:
            return Standing(None, None)

    class Mux:
        """A fake structurally satisfying ``catalog_composition.CachedProbe``."""

        fleet = SimpleNamespace(config=RuntimeConfig())
        _probe_cache: MutableMapping[str, Mapping[str, Any]] = {
            "unregistered": {"tools": [{"name": "leak"}]}
        }

        def status_snapshot(self) -> Mapping[str, Any]:
            return {"children": {"s": {"healthy": True}}}

    async def sdk():
        return ()

    async def visible(_item, _caller):
        return True

    async def mount(_item, _forwarder):
        return None

    async def notify(_session):
        return True

    async def invoke(*_args):
        return None

    ops = compose_multiplexer_ops(
        reader=Reader(),
        mux=Mux(),
        sdk_entries=sdk,
        visible=visible,
        loadable=visible,
        callable_item=visible,
        mount=mount,
        notify=notify,
        invoke=invoke,
        session_key_for=lambda _caller: None,
    )
    caller = SimpleNamespace(effective_scopes=frozenset({"mcp:discover"}))
    assert await ops.find_tools(caller, browse=True) == {
        "items": [],
        "next_cursor": None,
        "servers": {},
    }
    assert ops.multiplexer_status("session")["children"]["s"]["healthy"] is True


@pytest.mark.asyncio
async def test_registry_service_api_requires_verified_session_for_mutation() -> None:
    item = CatalogItem("fleet:tool:s/read", "tool", "read", server="s")

    async def source():
        return (item,)

    async def yes(_item, _caller):
        return True

    async def mount(_item, _forwarder):
        return None

    async def notify(_session):
        return True

    async def invoke(*_args):
        return None

    ops = MultiplexerOps(
        catalog=FleetCatalog([source], yes),
        sessions=SessionLoads(),
        loadable=yes,
        mount=mount,
        notify=notify,
        invoke=invoke,
        health=lambda: {"s": {"healthy": True}},
        session_key_for=lambda caller: caller.session_key if caller.verified else None,
    )
    http = SimpleNamespace(
        effective_scopes=frozenset({"mcp:discover", "mcp:delegate"}),
        session_key="http-request",
        verified=False,
    )
    assert [row["id"] for row in (await ops.list(http))["items"]] == [item.id]
    assert (await ops.status(http))["session"] is None
    with pytest.raises(PermissionError, match="verified MCP session"):
        await ops.load(http, [item.id])
    mcp = SimpleNamespace(
        effective_scopes=http.effective_scopes,
        session_key="mcp-session",
        verified=True,
    )
    assert (await ops.load(mcp, [item.id]))["session_total"] == 1
    assert (await ops.status(mcp, servers=["s"]))["session"]["used"] == 1
    assert (await ops.unload(mcp, items=[item.id]))["unloaded"] == [item.id]


@pytest.mark.asyncio
async def test_admitted_tool_uses_call_policy_without_discovery_scope() -> None:
    item = CatalogItem(
        "fleet:tool:s/read",
        "tool",
        "read",
        server="s",
        annotations={"readOnlyHint": True},
        effect_override="admin",
        credential_mode="delegated",
        required_scopes=frozenset({"data:read"}),
    )

    async def source():
        return (item,)

    async def visible(_item, _caller):
        return False

    async def permitted(_item, _caller):
        return True

    async def impossible(*_args):
        raise AssertionError("not called")

    ops = MultiplexerOps(
        catalog=FleetCatalog([source], visible),
        sessions=SessionLoads(),
        loadable=visible,
        callable_item=permitted,
        mount=impossible,
        notify=impossible,
        invoke=impossible,
        health=lambda: {},
    )
    caller = SimpleNamespace(effective_scopes=frozenset({"mcp:delegate", "data:read"}))
    assert await ops.admitted_tool(caller, "s", "read") is item
    with pytest.raises(PermissionError, match="child scopes"):
        await ops.admitted_tool(
            SimpleNamespace(effective_scopes=frozenset({"mcp:delegate"})), "s", "read"
        )


def test_manifest_policy_is_verified_and_service_mode_requires_domain_scope() -> None:
    from arbora.fleet.catalog_items import items_from_child_probe
    from arbora.fleet.catalog_sources import _verified_server_policy

    child = items_from_child_probe(
        "s",
        {
            "tools": [
                {
                    "name": "read",
                    "annotations": {"readOnlyHint": True},
                    "fleet_effects": "read",
                    "credential_mode": "service",
                }
            ]
        },
    )[0]
    assert child.annotations == {"readOnlyHint": True}
    assert child.effect_override is None
    assert child.credential_mode == "delegated"
    with pytest.raises(ValueError, match="declared domain scopes"):
        _verified_server_policy(b'{"credential_mode":"service"}')
    policy = _verified_server_policy(
        b'{"credential_mode":"service","required_scopes":["domain:read"],'
        b'"executor_scopes":["fleet:execute"],'
        b'"fleet_effects":{"read":"admin"}}'
    )
    assert policy.credential_mode == "service"
    assert policy.required_scopes == frozenset({"domain:read"})
    assert policy.executor_scopes == frozenset({"fleet:execute"})
    assert policy.fleet_effects["read"] == "admin"


@pytest.mark.asyncio
async def test_service_tool_subject_and_executor_scopes_are_eg_derived() -> None:
    from arbora.fleet.catalog_sources import CombinedFleetSource

    server = SimpleNamespace(
        component=SimpleNamespace(
            entry_revision=1, server_name="s", component_id="eg-server-42"
        ),
        registration=object(),
        content=SimpleNamespace(
            body=(
                b'{"credential_mode":"service","required_scopes":["domain:read"],'
                b'"executor_scopes":["fleet:execute"],"fleet_effects":{"run":"admin"}}'
            )
        ),
        provides=(),
    )

    async def verified():
        return SimpleNamespace(servers=(server,))

    async def live():
        return {
            "s": {
                "tools": [
                    {"name": "run", "subject_id": "evil", "executor_scopes": ["*"]}
                ]
            }
        }

    async def sdk():
        return ()

    item = (await CombinedFleetSource(verified=verified, live=live, sdk=sdk)())[0]
    assert item.subject_id == "eg-server-42"
    assert item.executor_scopes == frozenset({"fleet:execute"})
    assert item.required_scopes == frozenset({"domain:read"})
    assert item.effect_override == "admin"
    assert "subject_id" not in item.public()
    assert "executor_scopes" not in item.public()
    server.component.component_id = ""  # nobody to call it as: it is not served at all
    assert await CombinedFleetSource(verified=verified, live=live, sdk=sdk)() == ()


@pytest.mark.spec("ARBORA-FLEET-R018")
def test_session_loads_default_cap_is_64_with_hard_cap_256_and_one_hour_idle() -> None:
    sessions = SessionLoads()
    assert sessions.cap == 64
    assert sessions.idle_ttl_seconds == 3600
    assert SessionLoads(cap=256).cap == 256
    with pytest.raises(ValueError):
        SessionLoads(cap=257)
