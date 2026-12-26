"""The served composition binds the digest channel and the outbox consumers.

``compose_served_invocation`` binds ``approval_digest_delivery`` (ARBORA-OPS-R918.5.1)
and one outbox runner for the trust-flag notice (ARBORA-OPS-R855.3.1) and the approver
notice (ARBORA-OPS-R918.6), and its start-up step starts the runner. Each path goes
through the composed bindings and the engine client, not through a module under test.
"""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.access.action_policy import ActionPolicies
from arbora.api.domain.fleet.approval_notifier import APPROVALS_TOPIC
from arbora.api.domain.fleet.outbox_consumer import TRUST_FLAG_TOPIC, OutboxRunner
from arbora.api.ops.approval_ports import APPROVAL_SCOPES
from arbora.core.settings import RuntimeConfig
from arbora.mcp_server.served_invocation import (
    compose_served_invocation,
    refused_fleet_effect,
)
from arbora.security import request_identity
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.key_cache import JwksCache
from tests.a2a._agent_library import Library
from tests.schema_pins import SchemaPins
from tests.test_served_operation_api import FakeClient, FakePool

USERS = [
    {"principal_id": "p:ed", "roles": ["editors"], "status": "active"},
    {"principal_id": "p:boss", "roles": ["admin"], "status": "active"},
]


def _lease(topic: str, key: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "record": {
            "intent": {
                "topic": topic,
                "key": key,
                "headers": {},
                "payload": msgpack.packb(payload),
            }
        }
    }


class _SystemConsensus:
    """The engine holds the process principal as System, as start-up requires."""

    async def get_identity(self, agent_id: str) -> dict[str, Any]:
        return {"agent_id": agent_id, "role": "System", "teams": [], "roles": []}


class NoticeClient(FakeClient):
    """The engine fake: identity users, a stored-query read and a two-topic outbox."""

    def __init__(self) -> None:
        super().__init__()
        self.consensus = _SystemConsensus()
        self.pending = {
            TRUST_FLAG_TOPIC: [
                _lease(TRUST_FLAG_TOPIC, "t1", {"asset": "a", "flag": "warned"})
            ],
            APPROVALS_TOPIC: [
                _lease(
                    APPROVALS_TOPIC,
                    "p1",
                    {
                        "approval_id": "approval:1",
                        "gate_class": "publishing",
                        "approver_roles": ["editors"],
                        "expires_at_ms": 9,
                    },
                )
            ],
        }
        self.acked: list[str] = []
        self.library = Library()

    async def _send(
        self, method: str, params: Any, graph: str | None, **kw: Any
    ) -> Any:
        if method == "Identity":
            return {"kind": "users", "value": USERS}
        if method in ("AgentLibrary", "AgentComponent"):
            return await self.library.answer(method, params)
        if method == "Uql":
            return {"rows": [{"principal": "p:author"}]}
        if method == "MutationOutbox":
            return self._outbox(params["op"])
        return await super()._send(method, params, graph, **kw)

    def _outbox(self, op: Any) -> dict[str, Any]:
        if op["op"] == "pull":
            return {"leases": list(self.pending[op["topics"][0]])}
        self.acked.append(op["lease"]["record"]["intent"]["key"])
        return {}


@pytest.fixture
def pinned_with_outbox(monkeypatch: pytest.MonkeyPatch) -> None:
    from medulla.generated import models

    monkeypatch.setattr(models, "MutationOutboxOpPull", object, raising=False)
    monkeypatch.setattr(models, "MutationOutboxOpAck", object, raising=False)


@pytest.fixture
def reach(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The governed reach channel, recording each notice that leaves."""
    from types import SimpleNamespace

    sent: list[str] = []

    def reach_user_sync(text: str, **_kw: Any) -> Any:
        sent.append(text)
        return SimpleNamespace(success=True, error=None)

    monkeypatch.setattr("arbora.messaging.service.reach_user_sync", reach_user_sync)
    return sent


def _compose(
    client: NoticeClient,
    monkeypatch: pytest.MonkeyPatch,
    *,
    pins: bool = True,
    **extra: Any,
) -> Any:
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "arbora-fixture")
    monkeypatch.setenv("KG_POLICY_VERSION", "policy:fixture")
    actor = ActorContext(
        actor_id="person:one",
        actor_type=ActorType.HUMAN,
        tenant_id="tenant:one",
        authenticated=True,
        roles=("kg:read", *sorted(APPROVAL_SCOPES)),
        credential_expires_at=int(time.time()) + 3600,
        used_by=SessionUse.REQUEST,
    )
    process = request_identity.mint_graph_session(actor, RuntimeConfig())
    return compose_served_invocation(
        config=RuntimeConfig(),
        keys=JwksCache(RuntimeConfig()),
        pool=FakePool(client),
        graph=process.graph,
        process_session=lambda: process,
        action_policies=ActionPolicies(),
        bindings=({"task_plan_schema_pins": SchemaPins()} if pins else {}) | extra,
        fleet_effect=refused_fleet_effect,
    )


# spec: ARBORA-OPS-R918.5.1
def test_served_bindings_deliver_the_digest_to_the_owners(
    monkeypatch: pytest.MonkeyPatch, reach: list[str]
) -> None:
    invocation = _compose(NoticeClient(), monkeypatch)
    bindings = invocation.services.runtime.bindings
    by_class = [{"gate_class": "publishing", "pending": 2, "oldest_age_ms": 4}]

    delivered = asyncio.run(bindings["approval_digest_delivery"](by_class))

    assert delivered == 1
    assert reach == ["Approvals digest. publishing: 2 pending, oldest 4 ms"]


# spec: ARBORA-OPS-R855.3.1, ARBORA-OPS-R918.6
def test_served_runner_ticks_the_trust_flag_and_approver_consumers(
    monkeypatch: pytest.MonkeyPatch,
    pinned_with_outbox: None,
    reach: list[str],
) -> None:
    client = NoticeClient()
    invocation = _compose(client, monkeypatch)
    runner = invocation.services.runtime.bindings["outbox_runner"]

    done = asyncio.run(runner.run_once())

    assert done == {TRUST_FLAG_TOPIC: 1, APPROVALS_TOPIC: 1}
    assert sorted(client.acked) == ["p1", "t1"]
    assert any("Asset a was flagged warned" in text for text in reach)
    assert any("approval:1" in text and "publishing" in text for text in reach)


# spec: ARBORA-OPS-R918.6
def test_process_startup_starts_the_runner_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    starts: list[str] = []
    monkeypatch.setattr(OutboxRunner, "start", lambda self: starts.append("start"))
    invocation = _compose(NoticeClient(), monkeypatch)
    assert invocation.process_startup is not None

    asyncio.run(invocation.process_startup())

    assert starts == ["start"]


@pytest.mark.spec("ARBORA-HOST-R051")
def test_the_start_that_arbora_waits_for_publishes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.api import task_plan_schema
    from arbora.api.domain.agent_host import shipped_library
    from arbora.deployment import assembly_library
    from arbora.fleet.loop_worker import LoopWorkerRunner
    from arbora.security.session import resolve_session

    published: list[str] = []

    def record(name: str) -> Any:
        async def publish(*_args: Any, **_kw: Any) -> Any:
            resolve_session()  # a publication is approved for a bound session only
            published.append(name)
            return {"tenant:one": {}}

        return publish

    monkeypatch.setattr(task_plan_schema, "publish_all", record("schemas"))
    monkeypatch.setattr(assembly_library, "publish_at_startup", record("library"))
    monkeypatch.setattr(shipped_library, "publish_at_startup", record("agents"))
    monkeypatch.setattr(OutboxRunner, "start", lambda self: None)
    monkeypatch.setattr(LoopWorkerRunner, "start", lambda self: None)
    invocation = _compose(NoticeClient(), monkeypatch, pins=False)

    asyncio.run(invocation.process_startup())
    assert published == []
    assert invocation.publication_waits("shipped_agents")
    # ARBORA-HOST-R051.3: nobody has read a rule yet, and the report says so.
    assert invocation.publication_waits("approval_rules")
    seed = invocation.health_probes["approval_seed"]()
    assert (seed["status"], seed["detail"]["approval_seed"]) == (
        "degraded",
        "not_attempted",
    )

    publications = invocation.background_services[0]
    tries = iter([False] * 3 + [True] * 9)
    monkeypatch.setattr(publications, "_clock", SimpleNamespace(sleep=_no_wait))
    asyncio.run(publications.run(lambda: next(tries)))
    assert sorted(set(published)) == ["agents", "library", "schemas"]


async def _no_wait(_seconds: float) -> None:
    await asyncio.sleep(0)


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
def test_the_boot_checks_the_broker_object_that_the_host_hands_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.identity import ports
    from arbora.identity.engine import IdentityUnavailable

    async def serving_broker() -> str:
        raise IdentityUnavailable("the serving broker was used")

    def second(*_args: Any) -> Any:
        raise AssertionError("the composition builds no broker of its own")

    monkeypatch.setattr(ports, "identity_broker", second)
    monkeypatch.setattr(OutboxRunner, "start", lambda self: None)
    invocation = _compose(NoticeClient(), monkeypatch, identity_broker=serving_broker)

    assert "identity_broker" not in invocation.services.runtime.bindings
    with pytest.raises(IdentityUnavailable, match="the serving broker was used"):
        asyncio.run(invocation.process_startup())


# spec: ARBORA-OPS-R918.6
def test_runner_schedule_uses_the_injected_wait_and_stops_on_request() -> None:
    ticks: list[int] = []
    waits: list[float] = []
    stopped = threading.Event()

    class Counting(OutboxRunner):
        async def run_once(self) -> dict[str, int]:
            ticks.append(1)
            return {}

    def wait(seconds: float) -> bool:
        waits.append(seconds)
        if len(waits) == 3:
            stopped.set()
        return stopped.is_set()

    runner = Counting((), _never_send, graph="g", interval_s=7.0, wait=wait)
    assert runner.start() is True and runner.start() is False
    runner._thread.join(timeout=30)  # type: ignore[union-attr]
    assert ticks == [1, 1, 1] and waits == [7.0, 7.0, 7.0]
    runner.stop()
    assert runner.start() is False


async def _never_send(method: str, params: dict[str, Any]) -> Any:
    raise AssertionError("no consumer is registered")


# spec: ARBORA-OPS-R918.6
def test_a_failed_tick_is_logged_and_does_not_end_the_schedule(
    pinned_with_outbox: None, caplog: pytest.LogCaptureFixture
) -> None:
    async def broken(method: str, params: dict[str, Any]) -> Any:
        raise RuntimeError("engine down")

    from arbora.api.domain.fleet.outbox_consumer import OutboxConsumer

    async def handle(event: Any) -> None:
        raise AssertionError("never reached")

    runner = OutboxRunner(
        (OutboxConsumer("t", "c", handle),), broken, graph="g", interval_s=1.0
    )
    with caplog.at_level("ERROR"):
        asyncio.run(runner.run_once())
    assert "tick failed" in caplog.text
