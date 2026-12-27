"""The host's observability field: owned state, separate per instance."""

from __future__ import annotations

from contextlib import asynccontextmanager

import pytest

from arbora.observability.state import Telemetry


def test_two_telemetry_objects_keep_separate_exporters_and_sequences():
    first, second = Telemetry(), Telemetry()
    first.install_exporter("exporter")
    assert first.exporter(lambda: "built") == "exporter"
    assert second.exporter(lambda: "built") == "built"
    first.reset_exporter()
    assert first.exporter(lambda: "rebuilt") == "rebuilt"
    a = first.next_event_sequence()
    assert first.next_event_sequence() > a
    assert not second.otel_initialized
    second.mark_otel_initialized(agent_instrumented=True)
    assert second.otel_initialized and second.agent_instrumented
    assert not first.otel_initialized


def test_two_health_states_keep_separate_windows_probes_and_authority():
    from arbora.observability.state import build_health_state

    first, second = build_health_state(), build_health_state()
    call = first.windows.begin("engine", 1.0)
    first.windows.end("engine", call, ok=False, elapsed=0.5)
    first.probes.bind("engine", lambda _session: {"status": "ok"})
    owner = first.authority.claim("session")
    assert second.windows.view(("engine",))["engine"] == ([], [])
    assert second.probes.get("engine") is None
    assert second.authority.session is None
    assert first.authority.release(owner)


def test_two_signal_buffers_keep_separate_rings_and_sequences():
    from arbora.observability.runtime_signals import record_runtime_signal
    from arbora.observability.state import GatewayTrend, RuntimeSignalBuffer

    first, second = RuntimeSignalBuffer(), RuntimeSignalBuffer()
    record_runtime_signal(first, "listener_restart", "telegram", {"delay_s": 1.0})
    assert len(first.snapshot()) == 1
    assert second.snapshot() == []
    assert first.next_sequence() == 0 and second.next_sequence() == 0
    assert len(first.drain()) == 1 and first.snapshot() == []
    one, other = GatewayTrend(), GatewayTrend()
    one.append_window({"avg": 1.0}, 50)
    assert other.history() == []


def test_two_metrics_objects_keep_separate_samplers():
    from arbora.observability.state import Metrics

    first, second = Metrics(), Metrics()

    def sampler() -> None:
        return None

    first.register(sampler)
    first.register(sampler)
    assert first.samplers() == (sampler,)
    assert second.samplers() == ()


def test_a_scrape_runs_the_samplers_of_the_metrics_it_is_given():
    from arbora.observability.gateway_metrics import (
        PROMETHEUS_AVAILABLE,
        render_metrics,
    )
    from arbora.observability.state import Metrics

    if not PROMETHEUS_AVAILABLE:
        return
    ran: list[str] = []
    first, second = Metrics(), Metrics()
    first.register(lambda: ran.append("first"))
    second.register(lambda: ran.append("second"))
    render_metrics(first)
    assert ran == ["first"]


def test_host_composition_samples_fleet_gauges_and_binds_the_evidence_store():
    from arbora.mcp_server.host_context import build_host_context
    from arbora.observability.metric_evidence import EngineMetricEvidence

    host = build_host_context()
    other = build_host_context()
    assert host.fleet.multiplexers.sample_child_health_gauges in (
        host.observability.metrics.samplers()
    )
    assert other.observability.metrics.samplers() != (
        host.observability.metrics.samplers()
    )
    store = host.observability.signals.gateway.store()
    assert isinstance(store, EngineMetricEvidence)
    assert other.observability.signals.gateway.store() is not store


class _ServiceRuntime:
    """The operation runtime's service door: it records the scopes each call asks for."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, frozenset[str]]] = []

    @asynccontextmanager
    async def as_service(self, tenant: str, *, required_scopes: frozenset[str]):
        self.asked.append((tenant, required_scopes))
        yield object()


async def _store_window(store) -> str:
    return await store.store_metric_window_evidence(
        b'{"avg": 5.0}',
        metric="gateway:latency",
        start_ms=1,
        end_ms=2,
        mime_type="application/json",
        source="gateway-health",
    )


@pytest.mark.spec("ARBORA-HOST-R039.4.1")
@pytest.mark.asyncio
async def test_a_network_host_stores_the_window_as_its_own_service_write(monkeypatch):
    """A network host has no stdio session; the write uses the service caller."""
    from types import SimpleNamespace

    from arbora.api.invoke import service_caller
    from arbora.api.invoke.service_caller import ServiceCallers
    from arbora.mcp_server.host_context import (
        bind_metric_evidence,
        build_host_context,
    )

    sent: list[tuple[str, dict, str, str]] = []

    async def send(_client, method, params, graph, *, key):
        sent.append((method, params, graph, key))
        return "sha256:abc"

    async def no_operation(*_args):
        raise AssertionError("evidence is one engine write, not an operation")

    monkeypatch.setattr(service_caller, "send_on_client", send)
    runtime = _ServiceRuntime()
    host = build_host_context()
    host.authority.bind_session(None)
    store = host.observability.signals.gateway.store()
    with pytest.raises(RuntimeError):
        await _store_window(store)

    callers = ServiceCallers(
        process_session=lambda: SimpleNamespace(tenant="t1"),
        runtime=runtime,
        graph="g1",
        invoke=no_operation,
    )
    bind_metric_evidence(host, SimpleNamespace(service_callers=callers))

    assert await _store_window(store) == "sha256:abc"
    assert runtime.asked == [("t1", frozenset({"blob:write"}))]
    method, params, graph, key = sent[0]
    assert (method, graph) == ("MediaPut", "g1")
    assert params["media_type"] == "application/json"
    assert key.startswith("metric-window:")


def test_two_error_stores_keep_separate_details_and_sinks():
    from arbora.observability.state import Errors

    first, second = Errors(), Errors()
    first.keep("correlation:a", {"error_class": "X"})
    first.bind_sink(print)
    assert first.detail("correlation:a") == {"error_class": "X"}
    assert second.detail("correlation:a") is None
    assert first.sink is print and second.sink is None
    for index in range(Errors.MAX_ENTRIES + 1):
        first.keep(f"correlation:{index}", {})
    assert first.detail("correlation:a") is None


def test_a_failure_is_recorded_in_the_store_the_entry_point_bound():
    from arbora.observability.state import Errors
    from arbora.security.error_surface import (
        bind_errors,
        public_error_payload,
        resolve_error_detail,
        unbind_errors,
    )

    mine = Errors()
    token = bind_errors(mine)
    try:
        ref = public_error_payload(RuntimeError("boom"))["error"]["detail_ref"]
        assert mine.detail(ref) is not None
        assert resolve_error_detail(ref) == mine.detail(ref)
    finally:
        unbind_errors(token)


def test_a_failure_reported_before_any_entry_point_bound_the_store_refuses():
    import contextvars

    from arbora.security.error_surface import ErrorsNotBound, public_error_payload

    def report() -> None:
        public_error_payload(RuntimeError("boom"))

    with pytest.raises(ErrorsNotBound):
        contextvars.Context().run(report)


@pytest.mark.asyncio
async def test_the_gateway_binds_the_host_error_store_for_each_request():
    from arbora.gateway.errors_scope import ErrorsScopeMiddleware
    from arbora.observability.state import Errors
    from arbora.security.error_surface import current_errors

    mine, seen = Errors(), []

    async def app(scope, receive, send) -> None:
        seen.append(current_errors())

    await ErrorsScopeMiddleware(app, mine)({"type": "http"}, None, None)
    assert seen == [mine]
    assert current_errors() is not mine


@pytest.mark.spec("ARBORA-HOST-R039.4")
def test_two_instances_keep_separate_health_windows_and_buffers():
    from arbora.mcp_server.host_context import build_host_context
    from arbora.observability.runtime_signals import record_runtime_signal

    first = build_host_context().observability
    second = build_host_context().observability
    call = first.health.windows.begin("engine", 1.0)
    first.health.windows.end("engine", call, ok=False, elapsed=0.5)
    first.health.probes.bind("engine", lambda _session: {"status": "ok"})
    record_runtime_signal(first.signals.runtime, "listener_restart", "t", {})
    first.signals.gateway.append_window({"avg": 1.0}, 50)
    first.errors.keep("correlation:a", {"error_class": "X"})
    first.telemetry.install_exporter("exporter")
    assert second.health.windows.view(("engine",))["engine"] == ([], [])
    assert second.health.probes.get("engine") is None
    assert second.signals.runtime.snapshot() == []
    assert second.signals.gateway.history() == []
    assert second.errors.detail("correlation:a") is None
    assert second.telemetry.exporter(lambda: "built") == "built"
    assert first.metrics is not second.metrics


def test_a_background_service_tick_reaches_the_error_surface_in_the_bound_store():
    import threading

    from arbora.mcp_server.background import BackgroundHost
    from arbora.observability.state import Errors
    from arbora.security.error_surface import public_error_payload

    mine, refs, ticked = Errors(), [], threading.Event()

    class Service:
        async def run(self, should_stop) -> None:
            refs.append(
                public_error_payload(RuntimeError("tick"))["error"]["detail_ref"]
            )
            ticked.set()

    host = BackgroundHost([Service()], mine)
    host.start()
    assert ticked.wait(5)
    host.stop()
    assert mine.detail(refs[0]) is not None


def test_a_wrapped_thread_root_carries_the_store_and_a_bare_thread_refuses():
    import threading

    from arbora.observability.state import Errors
    from arbora.security.error_surface import (
        ErrorsNotBound,
        bound_errors,
        carry_errors,
        public_error_payload,
    )

    outcomes: dict[str, object] = {}

    def report(name: str) -> None:
        try:
            outcomes[name] = public_error_payload(RuntimeError("x"))["error"][
                "detail_ref"
            ]
        except ErrorsNotBound as exc:
            outcomes[name] = exc

    mine = Errors()
    with bound_errors(mine):
        carried = threading.Thread(target=carry_errors(report), args=("carried",))
        bare = threading.Thread(target=report, args=("bare",))
        for thread in (carried, bare):
            thread.start()
            thread.join()
    assert mine.detail(outcomes["carried"]) is not None
    assert isinstance(outcomes["bare"], ErrorsNotBound)
