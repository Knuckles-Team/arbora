"""Several attempts at one act that only one may do, over the real engine (R009.18).

``PLACE issue`` makes what the attempts compete for and prints its reference.
``PLACE try REF N`` makes N attempts, which have all read it as open. They wait for a line
on the standard input before they act. Printed is what the engine answered to each.
"""

import asyncio
import json
import secrets
import sys
import time
from types import SimpleNamespace

from medulla import MedullaClient

from arbora.api.invoke.gate_class import BUILT_IN
from arbora.api.invoke.plan import EgPlanStore, PlanBinding
from arbora.api.invoke.plan_refusals import (
    ConfirmingPerson,
    PersonStanding,
    approval_id_for,
)
from arbora.api.ops import approvals
from arbora.core.settings import RuntimeConfig, load_config
from arbora.mcp_server import served_engine
from arbora.security.anonymous import (
    client_scope,
    session,
    session_context,
    validate_startup,
)


class _Gate:
    """Opens when a line comes, after all attempts have reached it."""

    def __init__(self, attempts):
        self._left, self._go = attempts, asyncio.Event()

    async def passed(self):
        self._left -= 1
        if not self._left:
            print("read", flush=True)
            await asyncio.to_thread(sys.stdin.readline)
            self._go.set()
        await self._go.wait()


class _Held:
    """The engine's leases, whose changes wait until every attempt has read."""

    def __init__(self, leases, attempts):
        self._leases, self._gate, self.answers = leases, _Gate(attempts), []

    def __getattr__(self, name):
        return getattr(self._leases, name)

    async def transition(self, **asked):
        await self._gate.passed()
        answer = await self._leases.transition(**asked)
        self.answers.append(answer["outcome"])
        return answer


def _store(leases):
    store = EgPlanStore(
        SimpleNamespace(control_leases=leases), lease_kind="arbora.plan"
    )

    async def record(*_lease, **_facts):
        """The process's record of a decision, which decides nothing here."""

    store._authority = SimpleNamespace(record=record)
    return store


def _binding(claims, place):
    return PlanBinding(
        op_id="workflows.create" if place == "answered" else "fleet.call",
        params_digest="a" * 64,
        principal=str(claims["principal"]),
        tenant=str(claims["tenant"]),
        policy_revision="p",
        registry_digest="b" * 64,
        effect="write",
        confirm="plan",
        asked_by_run="run:one" if place == "answered" else "",
    )


async def _issue(leases, binding, place):
    if place == "create":
        return f"twice:{secrets.token_hex(8)}"
    store = _store(leases)
    plan_ref = f"arbora_plan:{secrets.token_hex(24)}"
    gate = None if place == "plan" else BUILT_IN
    await store._issue(plan_ref, binding, None, gate, store._clock_ms())
    return plan_ref


async def _decide(leases, binding, plan_ref):
    async def record(_lease, _caller):
        return SimpleNamespace(sole_approver=False)

    caller = SimpleNamespace(
        principal="person:other",
        tenant=binding.tenant,
        roles=BUILT_IN.approver_roles,
        engine_claims={},
        principal_kind="human",
        delegated=False,
        local_way="",
        in_person=False,
        credential_kind="session",
        client="",
        own_request=True,
        mfa_at_ms=None,
        session=None,
    )
    context = SimpleNamespace(
        caller=caller,
        client=SimpleNamespace(control_leases=leases),
        services={},
        operation_services=SimpleNamespace(approvals=SimpleNamespace(record=record)),
    )
    item = approval_id_for(plan_ref)
    params = {"approval_id": item, "decision": "approved"}
    params["plan_digest"] = binding.params_digest
    await approvals.handle_approvals_decide(context, params, None)


async def _try(leases, binding, place, plan_ref):
    store = _store(leases)
    person = ConfirmingPerson(
        frozenset(BUILT_IN.approver_roles),
        store._clock_ms(),
        leases.transition,
        PersonStanding.SESSION,
    )
    if place == "plan":
        await store.consume(plan_ref, binding)
    elif place == "answered":
        await store._close_answered(None, plan_ref, binding, BUILT_IN, person)
    elif place == "own":
        item = await store._item(plan_ref, binding)
        await store._confirm_own(plan_ref, binding, BUILT_IN, item, person)
    else:
        await _decide(leases, binding, plan_ref)


async def _create(client, node_id, attempts):
    """Creates of one node, each with the key that arbora gives it."""
    loop, gate = asyncio.get_running_loop(), _Gate(1)

    def run_here(run):
        return asyncio.run_coroutine_threadsafe(run(), loop).result(30)

    served_engine.run_blocking = run_here
    engine = object.__new__(served_engine.ServedEngine)
    routed = SimpleNamespace(graph_name="tenant__local", _send=client._send)
    engine._session_client = lambda: routed
    await gate.passed()
    made = await asyncio.gather(
        *(
            asyncio.to_thread(engine.create_node, node_id, "BootProbe", {"n": 1})
            for _ in range(attempts)
        )
    )
    return ["applied" if one else "conflict" for one in made]


async def main():
    load_config()
    validate_startup(
        SimpleNamespace(host="127.0.0.1", auth_type="none"), RuntimeConfig()
    )
    claims, place, began = session_context(session()), sys.argv[2], time.monotonic()
    client = await MedullaClient.connect(
        auth_mode="none", tcp_addr=sys.argv[1], graph_name="tenant__local"
    )
    binding = _binding(claims, place)
    try:
        with client_scope(client, dict(claims)):
            if sys.argv[3] == "issue":
                print(await _issue(client.control_leases, binding, place))
                return
            ref, attempts = sys.argv[4], int(sys.argv[5])
            if place == "create":
                found = await _create(client, ref, attempts)
            else:
                held = _Held(client.control_leases, attempts)
                ends = await asyncio.gather(
                    *(_try(held, binding, place, ref) for _ in range(attempts)),
                    return_exceptions=True,
                )
                found = held.answers or [repr(end) for end in ends]
        print(json.dumps(found), flush=True)
        assert time.monotonic() - began < 60
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
