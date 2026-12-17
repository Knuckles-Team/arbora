"""A pause on a real engine: pause, restart, still paused, resume, finish (ARBORA-CAPACITY-R756)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, cast

import pytest

from tests.test_real_boot import (
    AUDIENCE,
    HEAVY_BOOT_TEST_TIMEOUT_S,
    ISSUER,
    POLICY_VERSION,
    PROCESS_SUBJECT,
    TENANT,
    _booted_stack,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-CAPACITY-R756"),
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
]


def _engine(stack: dict[str, Any]) -> tuple[Any, Any]:
    """A fresh client of the engine, as a restarted or another replica's process builds it."""
    from medulla import MedullaClient

    from arbora.epistemic import ConnectClient, EpistemicClientPool
    from arbora.mcp_server.served_engine import ServedEngine

    pool = EpistemicClientPool(
        cast(ConnectClient, MedullaClient.connect),
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
    )
    return ServedEngine(pool), pool


def test_a_pause_survives_an_engine_restart_and_ends_with_its_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora import work_items
    from arbora.a2a.authority import WorkItemA2AAuthority
    from arbora.a2a.run_identity import A2ARunIdentity
    from arbora.core.settings import RuntimeConfig
    from arbora.fleet.run_pauses import PausedRunEnded, RunPauses
    from arbora.fleet.running_agents import EngineRunningAgents
    from arbora.security.key_cache import JwksCache
    from arbora.security.request_identity import (
        actor_from_bearer_token,
        mint_graph_session,
    )
    from arbora.security.session import use_session
    from arbora.semantic_provisioning import CONTROL_GRAPH

    with _booted_stack(extra_token_roles=("work:read", "work:write")) as stack:
        monkeypatch.setenv("AUTH_JWT_JWKS_URI", str(stack["issuer_jwks_uri"]))
        monkeypatch.setenv("AUTH_JWT_ISSUER", str(ISSUER))
        monkeypatch.setenv("AUTH_JWT_AUDIENCE", str(AUDIENCE))
        monkeypatch.setenv("KG_POLICY_VERSION", str(POLICY_VERSION))
        actor = asyncio.run(
            actor_from_bearer_token(stack["token"], keys=JwksCache(RuntimeConfig()))
        )
        session = mint_graph_session(actor, RuntimeConfig()).with_graph(CONTROL_GRAPH)
        run_id = f"pause-{uuid.uuid4().hex}"
        owner_ref = WorkItemA2AAuthority._owner_ref(session)

        def running(engine: Any) -> dict[str, str]:
            rows = EngineRunningAgents._owned_running(
                engine, session, TENANT, owner_ref, A2ARunIdentity()
            )
            return {
                str(r["metadata"]["a2a_run_id"]): (
                    "paused" if work_items.paused_at(r) is not None else "running"
                )
                for r in rows
            }

        async def exercise() -> None:
            engine, pool = _engine(stack)
            with use_session(session):
                item_id, _ = work_items.submit_work_item_atomic(
                    engine,
                    kind="orchestrator_task",
                    queue="orchestrator_task",
                    resource_class="agent_dispatch",
                    tenant=TENANT,
                    run_id=run_id,
                    idempotency_key=run_id,
                    payload_ref=run_id,
                    description="pause acceptance",
                    created_by=PROCESS_SUBJECT,
                    metadata={
                        "a2a_schema": A2ARunIdentity.metadata_schema,
                        "a2a_owner_ref": owner_ref,
                        "a2a_run_id": run_id,
                    },
                )
                claim = work_items.claim_specific(
                    engine, item_id, token=f"pause-worker:{run_id}", lease_ttl_s=600
                )
                assert claim is not None
                run = type("Run", (), {})()
                run.run_id, run.work_item_id, run.claim = run_id, item_id, claim
                assert (await asyncio.to_thread(running, engine)) == {run_id: "running"}
                assert work_items.write_pause(engine, item_id, paused=True)
                assert (await asyncio.to_thread(running, engine)) == {run_id: "paused"}
                await pool.close()

            stack["restart_engine"]()  # the engine reopens its durable store

            engine, pool = _engine(stack)
            with use_session(session):
                # A fresh process: the run is still paused in the record, and its
                # next model request holds (renewing the lease) until resumed.
                assert (await asyncio.to_thread(running, engine)) == {run_id: "paused"}
                held = asyncio.ensure_future(
                    RunPauses(lambda: engine, poll_s=0.2).hold(run)
                )
                await asyncio.sleep(1.0)
                assert not held.done()
                assert work_items.write_pause(engine, item_id, paused=False)
                await asyncio.wait_for(held, 10)
                assert (await asyncio.to_thread(running, engine)) == {run_id: "running"}
                # Paused again, then the run finishes: the pause ends with it.
                assert work_items.write_pause(engine, item_id, paused=True)
                held = asyncio.ensure_future(
                    RunPauses(lambda: engine, poll_s=0.2).hold(run)
                )
                await asyncio.sleep(0.6)
                assert (
                    work_items.commit_result(
                        engine, item_id, claim, outcome="succeeded", result_ref=run_id
                    )
                    == "committed"
                )
                with pytest.raises(PausedRunEnded):
                    await asyncio.wait_for(held, 10)
                final = work_items.get_work_item(engine, item_id)
                assert final is not None and final["status"] == "succeeded"
                assert work_items.paused_at(final) is None
                assert await asyncio.to_thread(running, engine) == {}
                await pool.close()

        try:
            asyncio.run(exercise())
        except Exception as exc:
            raise AssertionError(
                "pause on a real engine failed\n" + stack["logs"]()
            ) from exc
