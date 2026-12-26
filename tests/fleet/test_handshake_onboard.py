# ruff: noqa: F811
"""MCP handshake as the onboarding trigger (ARBORA-FLEET-R041.7 to R041.10).

The multiplexer announces each completed child handshake; the
:class:`HandshakeOnboarder` schedules one debounced, off-path pass through the
one ``FleetOnboarding.onboard`` function. EG is faked at the transport, as in
``test_fleet_onboarding``.
"""

from __future__ import annotations

import asyncio
import functools
import threading
from types import SimpleNamespace
from typing import Any, cast

import pytest
from mcp_types import Tool, ToolAnnotations

from arbora.fleet.catalog_graph import RESOURCES_URI
from arbora.fleet.child_mounts import ChildMounts
from arbora.fleet.child_transport import ChildTransport
from arbora.fleet.onboarding import FleetOnboarding, OnboardingTrigger
from arbora.fleet.onboarding_capture import FleetEndpoint
from arbora.fleet.onboarding_service import (
    SLOW_RETRY_S,
    HandshakeOnboarder,
    handshake_catalog_digest,
    served_catalog_digest,
)
from tests.engine_wire import applied
from tests.fleet.test_fleet_onboarding import (
    _HEAD_CATALOG,
    ALPHA,
    GRAPH,
    _head_digest,
    _onboarding,
    _RecordingSink,
    _Registry,
    _served_pack,
    eg,  # noqa: F401
)

#: A pass imports a lot at its first use, and the machine can be busy.
JOIN_S = 120.0
DEBOUNCE = 0.25


class _Clock:
    """A fake wait: records delays; the debounce wait blocks on a gate."""

    def __init__(self) -> None:
        self.delays: list[float] = []
        self.gate = threading.Event()
        self.on_wait: Any = None

    def __call__(self, seconds: float) -> bool:
        self.delays.append(seconds)
        if seconds == DEBOUNCE:
            self.gate.wait(10)
        elif seconds >= SLOW_RETRY_S:
            return True  # a controlled clock: the slow retry ends the run
        elif self.on_wait is not None:
            self.on_wait(seconds)
        return False


def _tools(*names: str) -> list[Any]:
    return [SimpleNamespace(name=n, inputSchema={"type": "object"}) for n in names]


class _Session:
    """A child session: a discover session has no ``initialize_result``."""

    def __init__(
        self,
        version: str = "1.0.0",
        prompts: Any = (),
        declaration: str = "",
        tools: Any = None,
    ) -> None:
        self.server_info = SimpleNamespace(version=version)
        self.initialize_result = None  # server/discover, not initialize
        self._prompts = list(prompts)
        self._declaration = declaration
        self._tools = tools

    async def list_tools(self) -> Any:
        return SimpleNamespace(tools=self._tools or _tools("lookup"))

    async def list_prompts(self) -> Any:
        return SimpleNamespace(prompts=self._prompts)

    async def list_resources(self) -> Any:
        listed = (
            [SimpleNamespace(uri="connector://resources", mimeType="application/json")]
            if self._declaration
            else []
        )
        return SimpleNamespace(resources=listed)

    async def read_resource(self, uri: str) -> Any:
        return SimpleNamespace(contents=[SimpleNamespace(text=self._declaration)])


def _handshake(
    mux: Any,
    name: str = "alpha-mcp",
    version: str = "1.0.0",
    tools: Any = None,
    prompts: Any = (),
    declaration: str = "",
) -> None:
    """Announce a completed discover handshake through the multiplexer's hook."""

    import asyncio

    session = _Session(version, prompts, declaration, tools)
    asyncio.run(
        mux.transport._announce_handshake(name, session, tools or _tools("lookup"))
    )


def _transport(
    probe_cache: dict[str, Any] | None = None,
    list_changed_tasks: set[Any] | None = None,
    publish_live_tools: Any = None,
    handshake_listener: Any = None,
) -> ChildTransport:
    """A child transport built from its data, with no multiplexer."""

    async def _no_publish(*_args: Any, **_kwargs: Any) -> None:
        return None

    transport = ChildTransport(
        child_catalog_fingerprints={},
        child_policy_admitted_tools={},
        fleet=SimpleNamespace(),
        list_changed_tasks=set() if list_changed_tasks is None else list_changed_tasks,
        probe_cache={} if probe_cache is None else probe_cache,
        publish_live_tools=publish_live_tools or _no_publish,
    )
    transport.set_handshake_listener(handshake_listener)
    return transport


def _setup(
    registry: _Registry, capture: Any = _served_pack, **kwargs: Any
) -> tuple[HandshakeOnboarder, SimpleNamespace, _Clock]:
    clock = _Clock()
    mux = SimpleNamespace(_fleet_onboarding=None, transport=_transport())
    onboarder = HandshakeOnboarder(
        onboarding=_onboarding(registry, capture),
        multiplexer=mux,
        endpoints=lambda: (ALPHA,),
        debounce_s=DEBOUNCE,
        wait=clock,
        **kwargs,
    )
    mux.transport._handshake_listener = onboarder.notify
    return onboarder, mux, clock


def _run(onboarder: HandshakeOnboarder, clock: _Clock) -> None:
    clock.gate.set()
    onboarder.drain(JOIN_S)


def _record(mux: Any) -> dict[str, Any]:
    return mux._fleet_onboarding["surfaces"]["alpha-mcp"]["onboarding"]


# spec: ARBORA-FLEET-R041.7
def test_completed_handshake_starts_one_pass_and_imports_full_pack(
    eg: _Registry,
) -> None:
    """ARBORA-FLEET-R041.7: the handshake alone onboards the connector."""

    onboarder, mux, clock = _setup(eg)

    _handshake(mux)  # nothing else is called
    _run(onboarder, clock)

    assert onboarder.passes_run == 1
    assert eg.attested == ["alpha-mcp"]
    assert [c for c, _b in _RecordingSink.imported] == ["alpha-mcp"]
    assert _record(mux)["outcome"] == "onboarded"
    assert _record(mux)["reason"] == "handshake"
    trigger = OnboardingTrigger("alpha-mcp", "handshake")
    assert trigger.reason == "handshake"


@pytest.mark.spec("ARBORA-FLEET-R041.8")
def test_discovery_failure_changes_digest_until_the_surface_is_read() -> None:
    """R041.8: a failed optional read must trigger a later recapture."""

    class _FailedPrompts:
        async def list_prompts(self) -> Any:
            raise RuntimeError("synthetic transport failure")

        async def list_resources(self) -> Any:
            return SimpleNamespace(resources=[])

    class _EmptySurfaces:
        async def list_prompts(self) -> Any:
            return SimpleNamespace(prompts=[])

        async def list_resources(self) -> Any:
            return SimpleNamespace(resources=[])

    class _FailedDeclaration:
        async def list_prompts(self) -> Any:
            return SimpleNamespace(prompts=[])

        async def list_resources(self) -> Any:
            return SimpleNamespace(resources=[SimpleNamespace(uri=RESOURCES_URI)])

        async def read_resource(self, _uri: str) -> Any:
            raise RuntimeError("synthetic secret endpoint failure")

    failed = asyncio.run(served_catalog_digest(_FailedPrompts(), _tools("lookup")))
    empty = asyncio.run(served_catalog_digest(_EmptySurfaces(), _tools("lookup")))
    failed_declaration = asyncio.run(
        served_catalog_digest(_FailedDeclaration(), _tools("lookup"))
    )

    assert failed != empty
    assert failed_declaration != empty


# spec: ARBORA-FLEET-R041.8
# spec: ARBORA-FLEET-R041.14
def test_reconnect_recaptures_only_on_content_digest_change(
    eg: _Registry,
) -> None:
    """ARBORA-FLEET-R041.8: unchanged reconnect renews; a change re-captures."""

    captured: list[str] = []

    async def capture(endpoint: FleetEndpoint, *, auth: Any = None) -> Any:
        captured.append(endpoint.name)
        return await _served_pack(endpoint, auth=auth)

    onboarder, mux, clock = _setup(eg, capture)
    _handshake(mux)
    _run(onboarder, clock)
    assert captured == ["alpha-mcp"]
    registers = len(eg.registers)

    _handshake(mux)  # unchanged reconnect
    onboarder.drain(JOIN_S)
    assert captured == ["alpha-mcp"]
    assert _record(mux)["outcome"] == "renewed"
    assert len(eg.registers) >= registers  # the lease was renewed, not re-imported
    assert eg.attested == ["alpha-mcp"]

    _handshake(mux, version="9.9.9")  # new serverInfo version, same content
    onboarder.drain(JOIN_S)
    assert len(captured) == 1  # the version is never a change signal

    _handshake(mux, tools=_tools("lookup", "extra"))  # a served tool changed
    onboarder.drain(JOIN_S)
    assert len(captured) == 2

    _handshake(mux, tools=_tools("lookup", "extra"), declaration='{"sources": []}')
    onboarder.drain(JOIN_S)
    assert len(captured) == 3  # connector://resources changed

    prompt = SimpleNamespace(
        model_dump=lambda **_k: {"name": "p", "_meta": {"team.knuckles/prompt": {}}}
    )
    _handshake(
        mux,
        tools=_tools("lookup", "extra"),
        declaration='{"sources": []}',
        prompts=[prompt],
    )
    onboarder.drain(JOIN_S)
    assert len(captured) == 4  # a prompt changed
    assert _record(mux)["catalog_digest"] != handshake_catalog_digest(
        _tools("lookup", "extra")
    )


# spec: ARBORA-FLEET-R041.8
def test_another_effect_of_a_tool_is_another_catalog() -> None:
    """The effect of a tool travels in its annotations, and the pack keeps it."""

    def digest(**hints: bool) -> str:
        tool = Tool(
            name="lookup",
            input_schema={},
            annotations=ToolAnnotations.model_validate(hints),
        )
        return handshake_catalog_digest([tool])

    reads = digest(readOnlyHint=True, destructiveHint=False)
    assert digest(readOnlyHint=False, destructiveHint=True) != reads
    assert digest(readOnlyHint=True, destructiveHint=False) == reads


# spec: ARBORA-FLEET-R041.8
def test_the_same_handshake_tries_a_pack_again_that_waited(eg: _Registry) -> None:
    """A pack that waits for its proof was not read, so the content counts as new."""
    onboarder, mux, clock = _setup(eg)
    prepare = FleetOnboarding.prepare
    waits = [True]

    async def prepared(self: Any, endpoint: Any, **more: Any) -> Any:
        if waits:
            waits.pop()
            self._pack_waits(endpoint, {"state": "unproven", "verified": False})
            return None
        return await prepare(self, endpoint, **more)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(FleetOnboarding, "prepare", prepared)
        _handshake(mux)
        _run(onboarder, clock)
        assert _record(mux)["outcome"] == "waiting" and eg.attested == []
        _handshake(mux)  # the server came back, with the same lists
        onboarder.drain(JOIN_S)
    assert _record(mux)["outcome"] == "onboarded" and eg.attested == ["alpha-mcp"]


# spec: ARBORA-FLEET-R041.14
def test_list_changed_notification_recaptures_through_the_one_pass() -> None:
    """A list_changed notification re-digests the child and notifies the listener."""

    import asyncio

    seen: list[dict[str, Any]] = []
    probe_cache: dict[str, Any] = {"alpha-mcp": {"tools": [], "error": None}}
    list_changed_tasks: set[Any] = set()
    publisher = SimpleNamespace(children={})
    transport = _transport(
        probe_cache=probe_cache,
        list_changed_tasks=list_changed_tasks,
        publish_live_tools=functools.partial(
            ChildMounts._publish_live_tools, cast(Any, publisher)
        ),
    )
    transport.set_handshake_listener(
        lambda name, **kw: seen.append({"name": name, **kw})
    )
    session = _Session(prompts=[])
    handler = transport._child_message_handler("alpha-mcp", [session])

    from mcp_types import PromptListChangedNotification

    async def drive() -> None:
        await handler(PromptListChangedNotification())  # type: ignore[arg-type]
        await handler(RuntimeError("transport fault"))  # not a list change: ignored
        await asyncio.gather(*list_changed_tasks)

    asyncio.run(drive())
    assert [item["reason"] for item in seen] == ["list_changed"]
    assert seen[0]["name"] == "alpha-mcp"
    # ARBORA-FLEET-R070: the changed child is re-probed on the next read.
    assert "alpha-mcp" not in probe_cache


# spec: ARBORA-FLEET-R041.8
def test_unchanged_pack_in_eg_renews_without_reattest(eg: _Registry) -> None:
    """A first handshake whose pack EG already holds renews through onboard."""

    import asyncio

    digest = asyncio.run(_head_digest(ALPHA, _HEAD_CATALOG))
    eg.heads["alpha-mcp"] = (_HEAD_CATALOG, digest)
    onboarder, mux, clock = _setup(eg)

    _handshake(mux)
    _run(onboarder, clock)

    assert eg.attested == []
    assert _record(mux)["outcome"] == "renewed"


# spec: ARBORA-FLEET-R041.9
def test_failed_capture_serves_tools_reports_gap_and_retries_with_backoff(
    eg: _Registry,
) -> None:
    """ARBORA-FLEET-R041.9: two failures, then success; serving never blocks."""

    calls = 0
    states: list[dict[str, Any]] = []

    async def capture(endpoint: FleetEndpoint, *, auth: Any = None) -> Any:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise ConnectionError("alpha refused the session")
        return await _served_pack(endpoint, auth=auth)

    onboarder, mux, clock = _setup(eg, capture, retry_base_s=5.0, retry_cap_s=8.0)
    clock.on_wait = lambda _s: states.append(dict(_record(mux)))

    _handshake(mux)  # returns at once: the failing pass runs off this path
    assert calls == 0
    _run(onboarder, clock)

    assert calls == 3
    assert clock.delays == [DEBOUNCE, 5.0, 8.0]  # doubled, then capped
    assert [s["state"] for s in states] == ["backoff", "backoff"]
    assert states[0]["error"].startswith("ConnectionError")
    assert states[0]["attempts"] == 1
    assert states[1]["attempts"] == 2
    assert _record(mux)["outcome"] == "onboarded"  # reset on success
    assert _record(mux)["attempts"] == 0
    assert "error" not in _record(mux)


# spec: ARBORA-FLEET-R041.9
def test_retry_is_bounded(eg: _Registry) -> None:
    """ARBORA-FLEET-R041.9: the backoff gives up after max_attempts."""

    calls = 0

    async def capture(endpoint: FleetEndpoint, *, auth: Any = None) -> Any:
        nonlocal calls
        calls += 1
        raise ConnectionError("down")

    onboarder, mux, clock = _setup(eg, capture, max_attempts=3)
    _handshake(mux)
    _run(onboarder, clock)

    assert calls == 3
    assert _record(mux)["state"] == "failed"
    assert _record(mux)["attempts"] == 3


# spec: ARBORA-FLEET-R041.7
def test_reconnect_bursts_are_debounced(eg: _Registry) -> None:
    """ARBORA-FLEET-R041.7: a burst of reconnects schedules one pass."""

    onboarder, mux, clock = _setup(eg)

    for _ in range(5):
        _handshake(mux)
    _run(onboarder, clock)

    assert onboarder.passes_run == 1
    assert eg.attested == ["alpha-mcp"]


# spec: ARBORA-FLEET-R041.9
def test_listener_failure_never_breaks_the_handshake() -> None:
    """ARBORA-FLEET-R041.9: a broken listener cannot fail serving."""

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("scheduler down")

    _handshake(SimpleNamespace(transport=_transport(handshake_listener=boom)))
    _handshake(SimpleNamespace(transport=_transport(handshake_listener=None)))


# spec: ARBORA-FLEET-R041.10
def test_large_shrink_on_handshake_waits_for_mass_withdrawal_approval(
    eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ARBORA-FLEET-R041.10: the handshake pass never bypasses EG's hold."""

    imports = 0

    async def held(self: Any, pack: Any, *, allow_mass_withdrawal: bool = False) -> Any:
        nonlocal imports
        assert allow_mass_withdrawal is False  # no operator approval on a handshake
        imports += 1
        violation = SimpleNamespace(
            code=SimpleNamespace(value="PACK_MASS_WITHDRAWAL"),
            uri="",
            detail="drops 9 of 10 tools",
        )
        return SimpleNamespace(result="rejected", violations=[violation])

    monkeypatch.setattr(_RecordingSink, "import_pack", held)
    onboarder, mux, clock = _setup(eg)

    _handshake(mux, tools=_tools("lookup"))  # the reconnect drops most tools
    _run(onboarder, clock)

    assert imports == 1  # one attempt through the one onboard; no retry storm
    assert clock.delays == [DEBOUNCE]
    assert _record(mux)["state"] == "awaiting_approval"
    assert "PACK_MASS_WITHDRAWAL" in _record(mux)["error"]
    assert isinstance(onboarder.onboarding, FleetOnboarding)


# spec: ARBORA-FLEET-R041.10
@pytest.mark.parametrize(
    "codes", [("MALFORMED_BODY",), ("MALFORMED_BODY", "PACK_MASS_WITHDRAWAL")]
)
def test_only_the_code_of_the_engine_asks_for_an_approval(
    codes: tuple[str, ...], eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A text that names the code holds nothing, nor does a fault no approval lifts."""

    async def rejected(self: Any, pack: Any, **_options: Any) -> Any:
        found = [
            SimpleNamespace(
                code=SimpleNamespace(value=code), uri="", detail="PACK_MASS_WITHDRAWAL"
            )
            for code in codes
        ]
        return SimpleNamespace(result="rejected", violations=found)

    monkeypatch.setattr(_RecordingSink, "import_pack", rejected)
    onboarder, mux, clock = _setup(eg)
    _handshake(mux, tools=_tools("lookup"))
    _run(onboarder, clock)
    assert _record(mux)["state"] != "awaiting_approval"


# spec: ARBORA-FLEET-R041.18
def test_handshake_pass_scopes_its_loop_transports(
    eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ARBORA-FLEET-R041.18: a pack-changing handshake on the fresh loop.

    The serving loop holds the pool's tenant client while the worker thread's
    ``asyncio.run`` loop runs the pass. Before the scope existed, the pass
    refused with ``live client belongs to another event loop``. The pass now
    owns temporary transports, closes them on exit and leaves the serving
    client in place.
    """

    import asyncio
    import contextlib

    from arbora.epistemic import EpistemicClient, EpistemicClientPool
    from arbora.mcp_server.served_engine import (
        SessionRoutedClient,
        _session_context,
    )
    from tests.fleet.test_fleet_onboarding import _session

    class _LoopClient(EpistemicClient):
        """A pooled transport client bound to the loop that connected it."""

        placement: Any = None
        cluster_topology: Any = None

        def __init__(self, **kwargs: Any) -> None:
            self.graph = kwargs["graph_name"]
            self.context = kwargs.get("verified_context")
            self.loop = asyncio.get_running_loop()
            self.reader = asyncio.create_task(asyncio.Event().wait())
            self.closed = False
            self.close_count = 0

        async def health(self) -> dict[str, Any]:
            return {"status": "ok"}

        @contextlib.contextmanager
        def use_verified_context(self, context: Any) -> Any:
            previous = self.context
            self.context = context
            try:
                yield self
            finally:
                self.context = previous

        async def _send(
            self,
            method: str,
            params: Any,
            graph: Any,
            *,
            idempotency_key: Any = None,
        ) -> Any:
            return await eg._send(
                method, params, graph, idempotency_key=idempotency_key
            )

        async def close(self) -> None:
            assert asyncio.get_running_loop() is self.loop
            self.close_count += 1
            self.reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.reader
            self.closed = True

    clients: list[_LoopClient] = []
    monkeypatch.setattr(
        eg,
        "_on_ApplyChangeEnvelopeDraft",
        lambda params, _key: applied(params),
        raising=False,
    )

    async def connect(**kwargs: Any) -> _LoopClient:
        client = _LoopClient(**kwargs)
        clients.append(client)
        return client

    pool = EpistemicClientPool(connect)
    monkeypatch.setattr(
        eg,
        "for_graph",
        lambda graph: SimpleNamespace(async_client=SessionRoutedClient(pool, graph)),
    )
    # One tenant for serving and the pass, as in the served process.
    caller = _session_context(_session())

    async def serving() -> None:
        serving_client = await pool.connected_client(caller, GRAPH)

        onboarder, mux, clock = _setup(eg)
        # announce the completed handshake (alpha-mcp has no seen digest: the
        # pass imports); notify is the synchronous scheduling step
        onboarder.notify(
            ALPHA.name,
            server_version="1.0.0",
            digest=handshake_catalog_digest(_tools("lookup")),
        )
        clock.gate.set()
        onboarder.drain(JOIN_S)  # join the worker's asyncio.run loop

        assert _record(mux)["outcome"] == "onboarded"
        assert eg.attested == ["alpha-mcp"]
        assert [name for name, _b in _RecordingSink.imported] == ["alpha-mcp"]
        for client in clients:
            if client is serving_client:
                continue
            assert client.closed and client.close_count == 1
            assert client.loop is not asyncio.get_running_loop()
        assert pool.graph_count == 1
        assert await pool.connected_client(caller, GRAPH) is serving_client
        await pool.close()

    asyncio.run(serving())


@pytest.mark.spec("ARBORA-FLEET-R101.52")
def test_a_release_that_comes_back_is_onboarded_at_once(eg: _Registry) -> None:
    """The open session shows the change, and no new handshake follows."""
    onboarder, mux, clock = _setup(eg)
    _handshake(mux)
    _run(onboarder, clock)
    assert onboarder.onboarding.seen
    onboarder.release_changed("alpha-mcp")
    onboarder.drain(JOIN_S)
    assert onboarder.passes_run == 2


@pytest.mark.spec("ARBORA-FLEET-R101.52")
def test_a_connector_that_keeps_changing_waits_longer_each_time(eg: _Registry) -> None:
    now = [10_000.0]
    onboarder, _mux, clock = _setup(eg, clock=lambda: now[0])
    clock.gate.set()
    pauses = []
    for _ in range(4):
        onboarder.release_changed("alpha-mcp")
        onboarder.drain(JOIN_S)
        pauses.append(onboarder._pause_s("alpha-mcp"))
    assert pauses == [DEBOUNCE * n for n in (1, 2, 4, 8)]
    now[0] += 3600
    onboarder.release_changed("alpha-mcp")
    onboarder.drain(JOIN_S)
    assert onboarder._pause_s("alpha-mcp") == DEBOUNCE


@pytest.mark.spec("ARBORA-FLEET-R101.52")
def test_a_pass_from_before_the_change_does_not_count_as_the_present_one(
    eg: _Registry,
) -> None:
    onboarder, _mux, _clock = _setup(eg)
    onboarding = onboarder.onboarding
    before = onboarding.replaced.get("alpha-mcp", 0)
    onboarding.forget_seen("alpha-mcp")
    onboarding._note_seen("alpha-mcp", ("old",), before)
    assert "alpha-mcp" not in onboarding.seen


@pytest.mark.spec("ARBORA-FLEET-R101.52")
def test_the_running_service_hears_of_each_change(
    eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The onboarder of the service, not another one, forgets what it has seen."""
    from arbora.fleet import onboarding_service
    from arbora.fleet.configured_fleet import ConfiguredView

    view = ConfiguredView({})
    dropped: list[str] = []
    view.proof_dropped = dropped.append
    monkeypatch.setattr(onboarding_service, "registry_view", lambda: view)
    onboarder, _mux, clock = _setup(eg)
    clock.gate.set()
    onboarder.onboarding.seen["alpha-mcp"] = ("old",)
    onboarding_service._onboard_on_change(onboarder)
    view.drop_proof("alpha-mcp")
    assert dropped == ["alpha-mcp"]
    assert onboarder.onboarding.seen.get("alpha-mcp") != ("old",)
    onboarder.drain(JOIN_S)
    assert onboarder.passes_run == 1


@pytest.mark.spec("ARBORA-FLEET-R041.2.1")
def test_a_registered_connector_is_read_without_a_handshake(
    eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It does not answer at first: its state says so, and the next try imports it."""
    from arbora.fleet import onboarding_service
    from arbora.fleet.configured_fleet import ConfiguredView

    asked: list[str] = []

    async def capture(endpoint: Any, **more: Any) -> Any:
        asked.append(endpoint.name)
        if len(asked) == 1:
            raise OSError("not reachable yet")
        return await _served_pack(endpoint, **more)

    view = ConfiguredView({})
    monkeypatch.setattr(onboarding_service, "registry_view", lambda: view)
    onboarder, mux, clock = _setup(eg, capture)
    states: list[tuple[str, str]] = []
    kept = onboarder._record

    def noted(*args: Any, **more: Any) -> None:
        kept(*args, **more)
        record = _record(mux)
        states.append((record["state"], record.get("error", "")))

    monkeypatch.setattr(
        HandshakeOnboarder, "_record", lambda _self, *a, **m: noted(*a, **m)
    )
    onboarding_service._onboard_on_change(onboarder)
    view.read_soon("alpha-mcp")
    _run(onboarder, clock)
    assert len(asked) == 2 and eg.attested == ["alpha-mcp"]
    assert ("backoff", True) in [(state, bool(error)) for state, error in states]
    record = _record(mux)
    assert (record["reason"], record["state"]) == ("registered", "idle")
    assert record["outcome"] == "onboarded"
