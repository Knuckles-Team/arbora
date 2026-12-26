"""A pause on a real engine: pause, restart, still paused, resume, finish (ARBORA-CAPACITY-R756).

Only the engine is real here (the served stack's connector and pack provisioning are not
part of a pause): the engine process is started as the booted-stack fixture starts it and
the process principal is admitted as its system identity, then every call goes through the
production WorkItem functions.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

import pytest

from tests.test_real_boot import (
    _INHERITED_ENV,
    _INHERITED_ENV_PREFIXES,
    AUDIENCE,
    BOOT_TIMEOUT_S,
    HEAVY_BOOT_TEST_TIMEOUT_S,
    POLICY_VERSION,
    PROCESS_SUBJECT,
    TENANT,
    TENANT_GRAPH,
    _admit_process_identity,
    _heavy_engine_slot,
    _server_binary,
    _terminate,
    _wait,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-CAPACITY-R756"),
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
]


@contextlib.contextmanager
def _engine_process(
    engine_env: Mapping[str, str] = MappingProxyType({}),
) -> Iterator[dict[str, Any]]:
    """One engine on a private socket and store, with a restart over the same store."""
    import hashlib

    secret, signer_key = uuid.uuid4().hex, uuid.uuid4().hex
    root = Path(tempfile.mkdtemp(prefix="gos-pause-"))
    socket_dir = Path(tempfile.mkdtemp(prefix="eg-", dir="/tmp"))
    socket_path = socket_dir / "eg.sock"
    (root / "store").mkdir()
    log = (root / "eg.log").open("wb")
    env = {
        **{
            k: v
            for k, v in os.environ.items()
            if k in _INHERITED_ENV or k.startswith(_INHERITED_ENV_PREFIXES)
        },
        "GRAPH_SERVICE_AUTH_SECRET": secret,
        "MEDULLA_AUDIENCE": AUDIENCE,
        "MEDULLA_TENANT": TENANT,
        "MEDULLA_POLICY_VERSION": POLICY_VERSION,
        "MEDULLA_REQUIRE_OIDC": "false",
        "MEDULLA_SECURITY_STATE_DIR": str(root / "security"),
        "MEDULLA_CONNECTOR_PACK_IMPORTERS": "*=principal:sha256:"
        + hashlib.sha256(PROCESS_SUBJECT.encode()).hexdigest(),
        "MEDULLA_SIGNER_KEYS_JSON": json.dumps(
            {
                PROCESS_SUBJECT: {
                    "key": signer_key,
                    "allowed_roles": [f"tenant:{TENANT}"],
                    "may_grant_system": True,
                }
            }
        ),
    }
    command = [
        _server_binary(),
        "--socket-path",
        str(socket_path),
        "--persist-dir",
        str(root / "store"),
    ]
    processes: list[subprocess.Popen[Any]] = []

    def start() -> None:
        processes[:] = [
            subprocess.Popen(
                command,
                env={**env, **engine_env},
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        ]
        _wait(
            lambda: socket_path.exists() and processes[0].poll() is None,
            timeout=BOOT_TIMEOUT_S,
            what="the medulla socket",
            logs=lambda: (root / "eg.log").read_text(errors="replace"),
        )

    try:
        with _heavy_engine_slot():
            start()
            asyncio.run(_admit_process_identity(socket_path, secret, signer_key))

            def restart() -> None:
                _terminate(processes[0])
                socket_path.unlink(missing_ok=True)
                start()

            yield {
                "socket_path": str(socket_path),
                "secret": secret,
                "signer_key": signer_key,
                "restart_engine": restart,
                "logs": lambda: (root / "eg.log").read_text(errors="replace")[-4000:],
            }
    finally:
        for process in processes:
            _terminate(process)
        log.close()
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(socket_dir, ignore_errors=True)


def _engine(stack: dict[str, Any], process: Any = None) -> tuple[Any, Any]:
    """A fresh client of the engine, as a restarted or another replica's process builds it."""
    from medulla import MedullaClient

    from arbora.epistemic import ConnectClient, EpistemicClientPool
    from arbora.mcp_server.served_engine import ServedEngine

    pool = EpistemicClientPool(
        cast(ConnectClient, MedullaClient.connect),
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
    )
    return ServedEngine(pool, process_session=lambda: process), pool


async def _retried_while_paused(
    engine: Any, item_id: str, claim: Any, run: Any, running: Any
) -> tuple[Any, Any]:
    """Pause, send the item back to ready for a retry, claim it again: still paused."""
    from arbora import work_items
    from arbora.run_pauses import RunPauses

    run_id = run.run_id
    # Paused, then the item goes back to ready for a retry: it keeps the
    # record, and is paused again as soon as it is held.
    assert work_items.write_pause(engine, item_id, paused=True)
    assert work_items.defer_work_item(engine, item_id, claim, next_retry_at=time.time())
    deferred = work_items.get_work_item(engine, item_id)
    assert deferred is not None and deferred["status"] == "ready"
    assert work_items.paused_at(deferred) is not None
    assert await asyncio.to_thread(running, engine) == {}
    claim = work_items.claim_specific(
        engine, item_id, token=f"pause-worker-2:{run_id}", lease_ttl_s=600
    )
    assert claim is not None
    run.claim = claim
    assert (await asyncio.to_thread(running, engine)) == {run_id: "paused"}
    held = asyncio.ensure_future(RunPauses(lambda: engine, poll_s=0.2).hold(run))
    await asyncio.sleep(0.6)
    assert not held.done()
    return claim, held


def _state_of(row: Any) -> tuple[str, str]:
    from arbora import work_items

    state = "running" if work_items.paused_at(row) is None else "paused"
    return str(row["metadata"]["a2a_run_id"]), state


def test_a_pause_survives_an_engine_restart_and_ends_with_its_run() -> None:
    from arbora import work_items
    from arbora.a2a.authority import WorkItemA2AAuthority
    from arbora.a2a.run_identity import A2ARunIdentity
    from arbora.fleet.running_agents import _OwnRuns
    from arbora.run_pauses import PausedRunEnded, RunPauses
    from arbora.security.session import use_session
    from arbora.semantic_provisioning import ensure_base_graphs
    from tests.a2a.test_tool_task_native import _session

    with _engine_process() as stack:
        session = _session().with_graph(TENANT_GRAPH)
        run_id = f"pause-{uuid.uuid4().hex}"
        owner_ref = WorkItemA2AAuthority._owner_ref(session)

        def running(engine: Any) -> dict[str, str]:
            rows = _OwnRuns(engine, session, A2ARunIdentity()).running()
            return dict(map(_state_of, rows))

        async def exercise() -> None:
            engine, pool = _engine(stack, session)
            with use_session(session):
                # A fresh store has no graphs: the production boot step creates them.
                await ensure_base_graphs(engine=engine, session=session)
                item_id, _ = work_items.submit_work_item_atomic(
                    engine,
                    kind="orchestrator_task",
                    queue="orchestrator_task",
                    resource_class="agent_dispatch",
                    tenant=TENANT,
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
                run.session = session
                assert (await asyncio.to_thread(running, engine)) == {run_id: "running"}
                assert work_items.write_pause(engine, item_id, paused=True)
                assert (await asyncio.to_thread(running, engine)) == {run_id: "paused"}
                await pool.close()

            stack["restart_engine"]()  # the engine reopens its durable store

            engine, pool = _engine(stack, session)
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
                claim, held = await _retried_while_paused(
                    engine, item_id, claim, run, running
                )
                # The run finishes while paused: nothing lists it any more.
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
                assert await asyncio.to_thread(running, engine) == {}
                await pool.close()

        try:
            asyncio.run(exercise())
        except Exception as exc:
            raise AssertionError(
                "pause on a real engine failed\n" + stack["logs"]()
            ) from exc


@pytest.mark.spec("ARBORA-OPS-R022.2.36")
def test_the_stop_of_all_agents_is_kept_over_an_engine_restart() -> None:
    from arbora.agent_stop import AgentStops
    from arbora.security.session import use_session
    from arbora.semantic_provisioning import ensure_base_graphs
    from tests.a2a.test_tool_task_native import _session

    with _engine_process() as stack:
        session = _session().with_graph(TENANT_GRAPH)

        async def stopped_and_kept() -> None:
            engine, pool = _engine(stack, session)
            with use_session(session):
                await ensure_base_graphs(engine=engine, session=session)
                stops = AgentStops(lambda: engine)
                assert not await stops.stopped(session)
                first = await stops.write(session, "own", stopped=True, reason="one")
                await stops.write(session, "all", stopped=True)
                assert await stops.stopped(session)
                await pool.close()

            stack["restart_engine"]()

            engine, pool = _engine(stack, session)
            with use_session(session):
                stops = AgentStops(lambda: engine)
                assert await stops.read(session, "own") == first
                await stops.write(session, "own", stopped=False)
                assert await stops.stopped(session)
                await stops.write(session, "all", stopped=False)
                assert not await stops.stopped(session)
                # The same words as the first time are a new stop, not a repeat of it.
                await stops.write(session, "own", stopped=True, reason="one")
                assert await stops.stopped(session)
                await pool.close()

        try:
            asyncio.run(stopped_and_kept())
        except Exception as exc:
            raise AssertionError(
                "the stop on a real engine failed\n" + stack["logs"]()
            ) from exc
