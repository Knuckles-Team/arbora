"""arbora serves while the catalog warms (ARBORA-FLEET-R078)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, Literal

import pytest

from arbora.access.action_policy import ActionPolicies
from arbora.core.settings import RuntimeConfig
from arbora.fleet.state import FleetState
from arbora.mcp_server.catalog_warmup import CatalogWarmup
from arbora.mcp_server.host_caches import WarmupSlot
from arbora.security.process_authority import ProcessAuthority


@pytest.mark.spec("ARBORA-FLEET-R078")
def test_an_engine_timeout_is_retried_and_never_escapes() -> None:
    calls: list[int] = []
    after: list[str] = []

    async def compose() -> None:
        calls.append(1)
        if len(calls) < 3:
            raise TimeoutError("epistemic-graph RPC 'ConnectorPack' timed out")

    warmup = CatalogWarmup(
        compose, beside=lambda: after.append("onboard"), retry_base_s=0.0
    )
    warmup.run()
    state = warmup.state()
    assert state["status"] == "ready"
    assert state["attempts"] == 3
    assert state["last_error"] is None
    assert after == ["onboard"]


@pytest.mark.spec("ARBORA-FLEET-R078")
def test_a_retrying_warmup_reports_its_typed_state_and_stops() -> None:
    async def compose() -> None:
        raise TimeoutError("engine busy")

    warmup = CatalogWarmup(compose, retry_base_s=30.0)
    thread = warmup.start()
    deadline = time.monotonic() + 5
    while warmup.state()["status"] != "retrying" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert warmup.state()["status"] == "retrying"
    assert warmup.state()["last_error"] == "TimeoutError"
    warmup.stop()
    thread.join(timeout=5)
    assert warmup.state()["status"] == "stopped"


def _refused(reason: Literal["stale", "missing", "invalid"]) -> Exception:
    from arbora.api.domain.fleet import mcp_resource_reconciliation as gate

    result = gate.PublicationGateResult("reingestion-unreconciled", reason=reason)
    return gate.PublicationRefusedError(result)


@pytest.mark.parametrize("reason", ["stale", "missing"])
@pytest.mark.spec("ARBORA-FLEET-R027.11")
def test_a_receipt_past_its_age_is_renewed_beside_the_onboarding(
    reason: Literal["stale", "missing"],
) -> None:
    order: list[str] = []

    async def compose() -> None:
        order.append("compose")
        if "renew" not in order:
            raise _refused(reason)

    async def renew() -> None:
        order.append("renew")

    CatalogWarmup(
        compose,
        beside=lambda: order.append("onboard"),
        renew_receipt=renew,
        retry_base_s=0.0,
    ).run()
    assert order == ["onboard", "compose", "renew", "compose"]


@pytest.mark.spec("ARBORA-FLEET-R027.11")
def test_an_invalid_receipt_is_never_renewed() -> None:
    renewed: list[int] = []

    async def compose() -> None:
        raise _refused("invalid")

    async def renew() -> None:
        renewed.append(1)

    warmup = CatalogWarmup(compose, renew_receipt=renew)
    assert warmup._attempt() is False
    assert warmup.state()["last_error"] == "PublicationRefusedError:invalid"
    assert renewed == []


@pytest.mark.spec("ARBORA-FLEET-R078")
def test_a_catalog_read_before_install_is_a_retryable_refusal() -> None:
    from arbora.api.domain.fleet.catalog_reader import DeferredFleetCatalogReader
    from arbora.api.invoke.pipeline import OperationRefused

    reader = DeferredFleetCatalogReader()
    assert reader.installed is False
    with pytest.raises(OperationRefused) as caught:
        asyncio.run(reader.read())
    assert caught.value.code == "UNAVAILABLE"
    assert caught.value.details["reason"] == "catalog warming"
    assert caught.value.details["retry_after_s"] > 0


@pytest.mark.spec("ARBORA-FLEET-R078")
def test_boot_returns_while_the_catalog_composition_is_still_running(
    monkeypatch,
) -> None:
    import arbora.mcp_server.catalog_composition as composition
    import arbora.security.actor_context as actor_module
    import arbora.security.session as session_module
    from arbora.mcp_server import own_packs, server

    async def slow_compose(*_args: Any, **_kwargs: Any) -> None:
        await asyncio.sleep(2.0)

    monkeypatch.setattr(composition, "compose_catalog_authorities", slow_compose)
    monkeypatch.setattr(own_packs, "import_missing_own_packs", slow_compose)
    monkeypatch.setattr(actor_module, "use_actor", lambda _a: contextlib.nullcontext())
    monkeypatch.setattr(
        session_module, "use_session", lambda _s: contextlib.nullcontext()
    )
    began = time.monotonic()
    slot = WarmupSlot()
    warmup = server._start_catalog_warmup(
        slot,
        object(),
        SimpleNamespace(actor=None),
        object(),
        SimpleNamespace(fleet=FleetState()),
        ActionPolicies(),
        ProcessAuthority(config=RuntimeConfig()),
        object(),
        served_url="http://127.0.0.1:1/mcp",
        fleet_start=None,
    )
    assert time.monotonic() - began < 1.0
    state = slot.state()
    assert state is not None
    assert state["status"] == "warming"
    warmup.stop()


@pytest.mark.spec("ARBORA-FLEET-R078")
def test_the_warmup_composes_inside_its_own_client_scope(monkeypatch) -> None:
    """The warm-up loop never claims the serving loop's pooled engine clients.

    Without a temporary client scope the warm-up thread's loop and the
    serving loop share one pooled client, which refuses "live client belongs
    to another event loop" once the server is serving.
    """
    import arbora.mcp_server.catalog_composition as composition
    import arbora.security.actor_context as actor_module
    import arbora.security.session as session_module
    from arbora import epistemic
    from arbora.mcp_server import server

    scoped: list[bool] = []

    async def compose(**_kwargs: Any) -> None:
        scoped.append(epistemic._temporary_clients.get() is not None)

    monkeypatch.setattr(composition, "compose_catalog_authorities", compose)
    monkeypatch.setattr(actor_module, "use_actor", lambda _a: contextlib.nullcontext())
    monkeypatch.setattr(
        session_module, "use_session", lambda _s: contextlib.nullcontext()
    )
    monkeypatch.setattr(
        "arbora.fleet.onboarding_service.start_fleet_onboarding", lambda **_k: None
    )

    slot = WarmupSlot()
    reader = SimpleNamespace(installed=False)
    installed: list[dict[str, Any]] = []
    monkeypatch.setattr(
        composition,
        "install_catalog_authorities",
        lambda **authorities: installed.append(authorities),
    )

    async def own_packs(before: Callable[[], object], **_kwargs: Any) -> None:
        before()  # the store lacks them: the connectors are served meanwhile
        assert installed[0]["deferred_fleet"] is reader
        scoped.append(epistemic._temporary_clients.get() is not None)

    monkeypatch.setattr(
        "arbora.mcp_server.own_packs.import_missing_own_packs", own_packs
    )
    warmup = server._start_catalog_warmup(
        slot,
        object(),
        SimpleNamespace(actor=None),
        reader,
        SimpleNamespace(fleet=FleetState()),
        ActionPolicies(),
        ProcessAuthority(config=RuntimeConfig()),
        object(),
        served_url="http://127.0.0.1:1/mcp",
        fleet_start=None,
    )
    deadline = time.monotonic() + 5
    while warmup.state()["status"] != "ready" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert scoped == [True, True]


def _own() -> Any:
    return SimpleNamespace(connector="arbora")


@pytest.mark.parametrize("head", [None, "sha256:held"])
@pytest.mark.spec("ARBORA-FLEET-R078")
async def test_a_start_imports_its_own_packs_only_when_the_store_lacks_them(
    monkeypatch, head: str | None
) -> None:
    from arbora import semantic_provisioning
    from arbora.mcp_server import own_packs
    from arbora.security import anonymous

    imported: list[str] = []
    before: list[list[str]] = []

    async def status(_client: Any, _request: Any, _graph: str) -> Any:
        return SimpleNamespace(head=head, projection=None)

    async def provision(*, served_url: str, **_kwargs: Any) -> None:
        imported.append(served_url)

    monkeypatch.setattr(own_packs, "read_pack_status", status)
    monkeypatch.setattr(semantic_provisioning, "provision_semantic_content", provision)
    monkeypatch.setattr(anonymous, "session_context", lambda _s: {"tenant": "t"})
    monkeypatch.setattr(
        semantic_provisioning, "bind_session_graph", lambda _g: contextlib.nullcontext()
    )
    view = SimpleNamespace(async_client=object())
    engine = SimpleNamespace(graph_compute=SimpleNamespace(for_graph=lambda _g: view))
    done = await own_packs.import_missing_own_packs(
        engine=engine,
        session=SimpleNamespace(graph="g"),
        action_policies=None,
        served_url="http://127.0.0.1:1/mcp",
        before=lambda: before.append(list(imported)),
        providers=[_own],
    )
    assert done == (() if head else ("arbora",))
    # Once, before the first of them goes in.
    first: dict[str | None, list[Any]] = {None: [[]]}
    assert before == first.get(head, [])
    assert imported == ([] if head else ["http://127.0.0.1:1/mcp"])


@pytest.mark.spec("ARBORA-FLEET-R078")
async def test_own_packs_are_built_in_processes_of_their_own() -> None:
    from arbora.mcp_server.own_packs import _OwnPackBuilder

    builder = _OwnPackBuilder(["scion-sdk", "nobody"])
    try:
        pack = await builder(SimpleNamespace(connector="scion-sdk"))
        assert pack.connector == "scion-sdk" and pack.archive.entries
        with pytest.raises(RuntimeError, match="the pack of nobody is not built"):
            await builder(SimpleNamespace(connector="nobody"))
    finally:
        await builder.close()


@pytest.mark.spec("ARBORA-FLEET-R078")
async def test_a_build_process_gets_no_setting_of_this_process(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """Only named variables pass, so a new secret is never handed on by omission."""
    from scion_sdk.artifacts.delivered_pack import DeliveredPackError

    from arbora.mcp_server import own_packs

    program = tmp_path / "python"
    program.write_text(
        f"#!{sys.executable}\nimport json, os\nfrom pathlib import Path\n"
        f"Path({str(tmp_path / 'seen')!r}).write_text(json.dumps(dict(os.environ)))\n"
    )
    program.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(program))
    monkeypatch.setenv("ARBORA_MARKER", "only for the parent")
    with pytest.raises(DeliveredPackError, match="PACK_INVALID"):
        await own_packs._build_in_child("scion-sdk")
    seen = json.loads((tmp_path / "seen").read_text())
    assert "ARBORA_MARKER" not in seen and "PATH" in seen
    assert set(seen) <= {*own_packs.CHILD_ENVIRONMENT, "LC_CTYPE"}


@pytest.mark.spec("ARBORA-FLEET-R078")
async def test_own_packs_leave_the_engine_to_the_connectors_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora import semantic_provisioning
    from arbora.mcp_server import own_packs

    steps: list[str] = []
    content: Any = SimpleNamespace(connector="arbora")

    async def missing(*_args: Any) -> list[str]:
        return ["arbora"]

    async def built(_connector: str) -> Any:
        steps.append("built")
        return SimpleNamespace(archive=object())

    async def connectors() -> None:
        steps.append("connectors are in")

    async def provision(*, build: Any, **_kwargs: Any) -> None:
        await build(content)
        steps.append("imported")

    monkeypatch.setattr(own_packs, "_missing", missing)
    monkeypatch.setattr(own_packs, "_build_in_child", built)
    monkeypatch.setattr(semantic_provisioning, "provision_semantic_content", provision)
    await own_packs.import_missing_own_packs(
        engine=object(),
        session=object(),
        action_policies=None,
        served_url="http://127.0.0.1:1/mcp",
        connectors_first=connectors,
        providers=[lambda: content],
    )
    assert steps == ["built", "connectors are in", "imported"]


@pytest.mark.spec("ARBORA-FLEET-R078")
def test_an_expired_engine_session_is_reestablished_and_composition_repeats() -> None:
    """A session that expired during a long warm-up is renewed, not retried stale."""
    from arbora.security.session import SessionExpiredError

    renewed: list[int] = []
    composed: list[bool] = []

    async def compose() -> None:
        # Fails with the expired session until the hook has renewed it.
        composed.append(bool(renewed))
        if not renewed:
            raise SessionExpiredError("Verified graph authority has expired")

    warmup = CatalogWarmup(
        compose, reestablish=lambda: renewed.append(1), retry_base_s=30.0
    )
    warmup.run()
    state = warmup.state()
    assert state["status"] == "ready"
    # One attempt: the renewal and the repeat happen inside it, with no backoff.
    assert state["attempts"] == 1
    assert composed == [False, True]
    assert renewed == [1]


@pytest.mark.spec("ARBORA-FLEET-R078")
def test_an_expired_session_without_a_renewal_hook_is_still_a_retried_failure() -> None:
    from arbora.security.session import SessionExpiredError

    async def compose() -> None:
        raise SessionExpiredError("Verified graph authority has expired")

    warmup = CatalogWarmup(compose, retry_base_s=30.0)
    thread = warmup.start()
    deadline = time.monotonic() + 5
    while warmup.state()["status"] != "retrying" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert warmup.state()["last_error"] == "SessionExpiredError"
    warmup.stop()
    thread.join(timeout=5)


@pytest.mark.spec("ARBORA-FLEET-R078")
def test_a_refused_publication_reports_its_closed_reason() -> None:
    from arbora.api.domain.fleet.mcp_resource_reconciliation import (
        PublicationGateResult,
        PublicationRefusedError,
    )

    async def compose() -> None:
        raise PublicationRefusedError(
            PublicationGateResult(status="reingestion-unreconciled", reason="stale")
        )

    warmup = CatalogWarmup(compose, retry_base_s=30.0)
    thread = warmup.start()
    deadline = time.monotonic() + 5
    while warmup.state()["status"] != "retrying" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert warmup.state()["last_error"] == "PublicationRefusedError:stale"
    warmup.stop()
    thread.join(timeout=5)
