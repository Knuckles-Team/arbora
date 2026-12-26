"""The lasting engine loop against a real engine (ARBORA-HOST-R053.6)."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any, cast

import msgpack
import pytest
from medulla import EngineResponseError
from medulla.generated import send_by_id

from arbora import epistemic
from arbora.bound_client import BoundClaimsClient
from arbora.core.engine_loop import EngineLoopSlot
from arbora.epistemic import (
    ClientContext,
    ConnectClient,
    EpistemicClientPool,
    TenantGraphBindingError,
    lasting_engine_loop,
    run_blocking,
)
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
)
from tests.fleet.test_run_pause_real_engine import _engine_process
from tests.test_real_boot import (
    AUDIENCE,
    HEAVY_BOOT_TEST_TIMEOUT_S,
    POLICY_VERSION,
    PROCESS_SUBJECT,
    TENANT_GRAPH,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-HOST-R053.6"),
]

_SCOPES = ("kg:read", "kg:write", "kv:read", "kv:write")


class Served:
    """A pool on the lasting loop of a host, and every connection it made."""

    def __init__(self, stack: dict[str, Any]) -> None:
        self.stack = stack
        self.made: list[Any] = []
        self.used: list[Any] = []
        self.pool = self.pool_on(stack["socket_path"])

    def pool_on(self, socket: str) -> EpistemicClientPool:
        async def connect(**given: Any) -> Any:
            self.made.append(await BoundClaimsClient.connect(**given))
            return self.made[-1]

        return EpistemicClientPool(
            cast(ConnectClient, connect),
            socket_path=socket,
            auth_secret=self.stack["secret"],
        )

    def ask(self, who: str, op: str, params: dict[str, Any], **where: Any) -> Any:
        """One request of ``who`` from code that waits for its answer."""
        pool = where.get("pool", self.pool)

        async def request() -> Any:
            claims = _claims(who, where.get("tenant"))
            graph = where.get("graph", TENANT_GRAPH)
            async with pool.bind(claims, graph) as client:
                self.used.append(client)
                key = f"{op}:{uuid.uuid4().hex}"
                answer = await send_by_id(client, op, params, idempotency_key=key)
                answer = getattr(answer, "payload", answer)
                packed = isinstance(answer, bytes)
                return msgpack.unpackb(answer, raw=False) if packed else answer

        return run_blocking(request)

    def put(self, who: str, value: bytes, **where: Any) -> Any:
        row = {"namespace": "test.loop", "key": "k", "shared": False, "value": value}
        return self.ask(who, "KvPut", row, **where)

    def get(self, who: str, **where: Any) -> Any:
        row = {"namespace": "test.loop", "key": "k", "shared": False}
        return self.ask(who, "KvGet", row, **where)


def _claims(who: str, tenant: str | None = None) -> ClientContext:
    claims = Runtime.claims(who, _SCOPES)
    return ClientContext(
        principal=who,
        tenant=tenant or claims["tenant"],
        audience=AUDIENCE,
        agent_id=who,
        roles=(),
        scopes=_SCOPES,
        policy_version=POLICY_VERSION,
    )


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    with _engine_process() as engine:
        asyncio.run(_prepare(Runtime(engine), engine["signer_key"]))
        yield engine


@pytest.fixture
def served(stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[Served]:
    slot = EngineLoopSlot()
    monkeypatch.setattr(epistemic, "ENGINE_LOOP", slot)
    slot.open(lasting_engine_loop(4))
    yield Served(stack)
    slot.close()


async def _set_roles(stack: dict[str, Any], who: str, *roles: str) -> None:
    async with Runtime(stack).as_principal(PROCESS_SUBJECT, "security:admin") as client:
        await client.consensus.register_identity(
            who,
            "Agent",
            [],
            list(roles),
            signer_id=PROCESS_SUBJECT,
            signer_key=stack["signer_key"],
        )


def test_two_persons_take_turns_on_one_connection(served: Served) -> None:
    """Each sees only their own record, and a lost right counts at the next request."""
    served.put(OWNER, b"owner")
    served.put(AGENT, b"agent")
    for _ in range(5):
        assert bytes(served.get(OWNER)["value"]) == b"owner"
        assert bytes(served.get(AGENT)["value"]) == b"agent"
    nodes = {"label": "Nothing", "limit": 1}
    served.ask(AGENT, "GetNodesByLabel", nodes)

    asyncio.run(_set_roles(served.stack, AGENT))
    with pytest.raises(EngineResponseError) as refused:
        served.ask(AGENT, "GetNodesByLabel", nodes)
    assert refused.value.code == "ACCESS_DENIED"
    served.ask(OWNER, "GetNodesByLabel", nodes)
    with pytest.raises(EngineResponseError):
        served.ask(AGENT, "GetNodesByLabel", nodes)
    assert len(served.made) == 1 and set(served.used) == set(served.made)


def test_two_tenants_never_share_a_connection(served: Served) -> None:
    served.put(OWNER, b"owner")
    with pytest.raises(TenantGraphBindingError):
        served.get(OWNER, tenant="another-tenant")
    assert len(served.made) == len(set(served.used)) == 1
    with contextlib.suppress(EngineResponseError):  # the engine may refuse it
        served.get(OWNER, tenant="another-tenant", graph="another-graph")
    assert bytes(served.get(OWNER)["value"]) == b"owner"
    assert len(served.made) == 2
    assert served.used[-1] is served.made[0] and served.used[-2] is served.made[1]


def test_the_engine_is_found_again_after_a_restart(served: Served) -> None:
    served.put(OWNER, b"before")
    served.stack["restart_engine"]()
    assert bytes(served.get(OWNER)["value"]) == b"before"
    assert len(served.made) == 1


class _Between:
    """A socket before the engine that loses the answer of one kind of request."""

    def __init__(self, folder: Path, engine: str) -> None:
        self.path, self.engine = str(folder / "b.sock"), engine
        self.lose = b"KvPut"
        self.sent = 0
        self.open_now: list[asyncio.StreamWriter] = []

    async def _carry(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.open_now.append(writer)
        from_engine, to_engine = await asyncio.open_unix_connection(self.engine)
        lost = asyncio.Event()

        async def there() -> None:
            while data := await reader.read(65536):
                if self.lose in data:
                    self.sent += 1
                    lost.set()
                to_engine.write(data)

        async def back() -> None:
            while data := await from_engine.read(65536):
                if lost.is_set():  # the engine did it; nobody hears of it
                    break
                writer.write(data)
            writer.close()

        ways = [asyncio.create_task(there()), asyncio.create_task(back())]
        await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
        for way in ways:
            way.cancel()
        to_engine.close()
        writer.close()

    @contextlib.asynccontextmanager
    async def open(self) -> AsyncIterator[None]:
        async with await asyncio.start_unix_server(self._carry, self.path):
            yield
            for writer in self.open_now:  # the loop keeps its connection open
                writer.close()


async def test_a_write_without_an_answer_is_not_sent_again(
    served: Served, tmp_path_factory: pytest.TempPathFactory
) -> None:
    await asyncio.to_thread(served.put, OWNER, b"first")
    before = (await asyncio.to_thread(served.get, OWNER))["version"]
    between = _Between(tmp_path_factory.mktemp("b"), served.stack["socket_path"])
    async with between.open():
        pool = served.pool_on(between.path)
        with pytest.raises(ConnectionError):
            await asyncio.to_thread(served.put, OWNER, b"second", pool=pool)
        # The same connection serves the next request, over a new socket.
        after = await asyncio.to_thread(served.get, OWNER, pool=pool)
    assert between.sent == 1 and len(served.made) == 2
    assert (bytes(after["value"]), after["version"]) == (b"second", before + 1)
