"""The account of a tree on the real engine: two processes, a restart, and the rights.

ARBORA-A2A-R043.4. Only the model is a stand-in here: a request "works" for a moment and
then used a known number of tokens. The reservations, the leases and the restart are real.
"""

from __future__ import annotations

import asyncio
import json
import random
import subprocess
import sys
import uuid
from typing import Any

import msgpack
import pytest

from arbora import work_items
from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.a2a.run_identity import A2ARunIdentity
from arbora.core.run_end import RunEnd, RunEnded
from arbora.core.tree_budget import Amount, Holder, Reservation, TreeBudget
from arbora.security.session import use_session
from arbora.semantic_provisioning import ensure_base_graphs
from arbora.tree_budgets import BUDGETS_NAMESPACE, TreeBudgets
from tests.a2a.test_tool_task_native import _session
from tests.access.test_approval_decision_real_engine import AGENT, Runtime, _prepare
from tests.fleet.test_run_pause_real_engine import _engine, _engine_process
from tests.test_real_boot import (
    HEAVY_BOOT_TEST_TIMEOUT_S,
    PROCESS_SUBJECT,
    TENANT,
    TENANT_GRAPH,
    _wait,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-A2A-R043.4"),
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
]

PARTS, AT_ONCE, EACH, ENOUGH_FOR = 80, 4, 100, 20
BUDGET, LOST = EACH * ENOUGH_FOR, 150


def _who() -> Any:
    """The person of these tests. Made at its use, because its proof ends after a while."""
    return _session().with_graph(TENANT_GRAPH)


def _run_that_works(engine: Any, name: str, lease_s: float) -> Holder:
    """The record of a run that this process holds for ``lease_s``."""
    item_id, _ = work_items.submit_work_item_atomic(
        engine,
        kind="orchestrator_task",
        queue="orchestrator_task",
        resource_class="agent_dispatch",
        tenant=TENANT,
        idempotency_key=name,
        payload_ref=name,
        description="budget acceptance",
        created_by=PROCESS_SUBJECT,
        metadata={
            "a2a_schema": A2ARunIdentity.metadata_schema,
            "a2a_owner_ref": WorkItemA2AAuthority._owner_ref(_who()),
            "a2a_run_id": name,
        },
    )
    claim = work_items.claim_specific(
        engine, item_id, token=f"budget:{name}", lease_ttl_s=lease_s
    )
    assert claim is not None
    return Holder(item_id, int(claim["fencing_token"]))


async def _works_off_its_parts(stack: dict[str, Any], root: str, name: str) -> None:
    """Half of the parts, a few at once, until each is done or refused."""
    engine, pool = _engine(stack, _who())
    budgets, places = TreeBudgets(lambda: engine), asyncio.Semaphore(AT_ONCE)
    chance = random.Random(name)
    holder = await asyncio.to_thread(_run_that_works, engine, name, 600)

    async def part(number: int) -> tuple[str, int]:
        async with places:
            mine = Reservation(f"{name}-{number}", holder, Amount(tokens=EACH))
            try:
                await budgets.reserve(root, mine)
            except RunEnded as ended:
                return ended.reason.value, 0
            await asyncio.sleep(chance.uniform(0.3, 0.6))
            used = chance.randint(80, EACH)
            await budgets.settle(root, mine.id, Amount(tokens=used), used)
            return "sent", used

    ends = await asyncio.gather(*map(part, range(PARTS // 2)))
    await budgets.read(root)
    print(json.dumps(ends))
    await pool.close()


def worker(stack: str, root: str, name: str) -> None:
    """One of the two processes."""
    with use_session(_who()):
        asyncio.run(_works_off_its_parts(json.loads(stack), root, name))


async def _begun(stack: dict[str, Any], root: str) -> None:
    """An open account, with a request of a run that dies at once."""
    engine, pool = _engine(stack, _who())
    await ensure_base_graphs(engine=engine, session=_who())
    budgets = TreeBudgets(lambda: engine)
    await budgets.open(root, TreeBudget(tokens=BUDGET))
    dies = await asyncio.to_thread(_run_that_works, engine, f"dies-{root}", 1)
    await budgets.reserve(root, Reservation("lost", dies, Amount(tokens=LOST)))
    await pool.close()


async def _account(stack: dict[str, Any], root: str) -> Any:
    engine, pool = _engine(stack, _who())
    try:
        return await TreeBudgets(lambda: engine).read(root)
    finally:
        await pool.close()


def _spent(stack: dict[str, Any], root: str) -> int:
    return int(asyncio.run(_account(stack, root)).spent.tokens)


def _workers(stack: dict[str, Any], root: str) -> list[subprocess.Popen[str]]:
    door = json.dumps({name: stack[name] for name in ("socket_path", "secret")})
    order = f"from {__name__} import worker; import sys; worker(*sys.argv[1:])"
    return [
        subprocess.Popen(
            [sys.executable, "-c", order, door, root, f"{name}-{root}"],
            stdout=subprocess.PIPE,
            text=True,
        )
        for name in ("one", "two")
    ]


def _restarted_in_the_middle(
    stack: dict[str, Any], root: str, workers: list[subprocess.Popen[str]]
) -> None:
    """Restart the engine after a quarter of the budget, while both processes work."""
    _wait(
        lambda: _spent(stack, root) >= BUDGET // 4,
        timeout=60,
        what="the first requests",
        logs=stack["logs"],
    )
    assert [process.poll() for process in workers] == [None, None]
    stack["restart_engine"]()


def _ends(workers: list[subprocess.Popen[str]]) -> list[tuple[str, int]]:
    """How each part ended, and the tokens that it used."""
    told = [process.communicate(timeout=240)[0] for process in workers]
    return [(how, used) for text in told for how, used in json.loads(text)]


def test_two_processes_and_a_restart_never_spend_more_than_the_budget() -> None:
    root = f"tree-{uuid.uuid4().hex}"
    with _engine_process() as stack, use_session(_who()):
        asyncio.run(_begun(stack, root))
        workers = _workers(stack, root)
        _restarted_in_the_middle(stack, root, workers)
        ends = _ends(workers)
        account = asyncio.run(_account(stack, root))
    used = [tokens for how, tokens in ends if how == "sent"]
    # Each request that was sent counts once, and the one of the dead run in full.
    assert account.spent.tokens == sum(used) + LOST, (account, ends)
    assert BUDGET - EACH < account.spent.tokens <= BUDGET
    assert not account.open and account.used_up == "tokens"
    # Every part has an end, and those that were not sent say why.
    assert len(ends) == PARTS and len(used) < PARTS // 2
    assert {how for how, _tokens in ends} == {"sent", RunEnd.BUDGET_USED_UP.value}


def test_no_other_writer_reaches_the_account() -> None:
    """What the engine serves to an ordinary caller with every right on key-values."""
    root = f"tree-{uuid.uuid4().hex}"
    with _engine_process() as stack, use_session(_who()):
        asyncio.run(_begun(stack, root))
        kept = asyncio.run(_account(stack, root))
        asyncio.run(_tries_to_write(stack, root))
        assert asyncio.run(_account(stack, root)) == kept


async def _tries_to_write(stack: dict[str, Any], root: str) -> None:
    from medulla import EngineResponseError
    from medulla.generated import send_by_id

    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    where = {"namespace": BUDGETS_NAMESPACE, "key": root}
    much = json.dumps({"budget": {"tokens": 10**12}}).encode()
    async with runtime.as_principal(AGENT, "kv:read", "kv:write") as client:

        async def send(method: str, **more: Any) -> Any:
            answer = await send_by_id(
                client,
                method,
                {**where, **more},
                TENANT_GRAPH,
                idempotency_key=uuid.uuid4().hex,
            )
            if isinstance(answer, bytes):
                return msgpack.unpackb(answer, raw=False)
            return answer

        assert not (await send("KvGet") or {}).get("value")
        for shared in (False, True):
            for method, more in (
                ("KvCas", {"expected_version": 0, "new": much}),
                ("KvPut", {"value": much}),
                ("KvDelete", {}),
            ):
                try:
                    await send(method, shared=shared, **more)
                except EngineResponseError as refused:
                    print(method, shared, refused.code)
