"""Trace export settings: the endpoint, the header parser and origin checks."""

from __future__ import annotations

import base64
import http.server
import logging
import threading
from collections.abc import Iterator

import pytest

from arbora.observability import custom_observability as co
from arbora.observability import langfuse_trust as lt
from arbora.observability import telemetry
from arbora.observability.state import Telemetry


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, ""),
        ({"OTEL_EXPORTER_OTLP_ENDPOINT": "collector:4318"}, "http://collector:4318"),
        (
            {
                "MEDULLA_OBS_ADDR": "https://obs",
                "OTEL_EXPORTER_OTLP_ENDPOINT": "x",
            },
            "https://obs",
        ),
        (
            {
                "OTEL_EXPORTER_OTLP_ENDPOINT": "https://c",
                "OTEL_TRACES_EXPORTER": "none",
            },
            "",
        ),
    ],
)
def test_otel_endpoint_follows_the_standard_variables(monkeypatch, env, expected):
    for name in (
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "MEDULLA_OBS_ADDR",
        "OTEL_TRACES_EXPORTER",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert telemetry.otel_endpoint() == expected
    if not expected:
        assert telemetry.configure_standard_otel(Telemetry()) is False


def test_otlp_headers_parse_and_reject_malformed_input():
    assert co.parse_otlp_headers("a=1,b=two") == {"a": "1", "b": "two"}
    with pytest.raises(ValueError):
        co.parse_otlp_headers("missing-separator")


@pytest.mark.parametrize(
    ("left", "right", "same"),
    [
        ("https://lf.example/api", "https://lf.example", True),
        ("https://lf.example", "https://other.example", False),
        ("http://lf.example", "https://lf.example", False),
    ],
)
def test_same_origin(left, right, same):
    assert co.same_origin(left, right) is same


@pytest.mark.parametrize(
    ("host", "ok"),
    [
        ("https://lf.example/", True),
        ("http://127.0.0.1:3000", True),
        ("http://lf.example", False),
        ("not-a-url", False),
    ],
)
def test_langfuse_host_requires_https_outside_loopback(host, ok):
    if ok:
        assert lt.resolve_langfuse_host(environ={"LANGFUSE_HOST": host}) == host.rstrip(
            "/"
        )
    else:
        with pytest.raises(ValueError):
            lt.resolve_langfuse_host(environ={"LANGFUSE_HOST": host})


@pytest.fixture
def collector() -> Iterator[http.server.ThreadingHTTPServer]:
    """A collector that answers 401 unless the request carries the expected sign-in."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            sent = self.headers.get("Authorization", "")
            self.server.seen.append(sent)  # type: ignore[attr-defined]
            self.send_response(200 if sent == self.server.expected else 401)  # type: ignore[attr-defined]
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.seen, server.expected = [], ""  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


PAIR = "Basic " + base64.b64encode(b"pk-test:sk-test").decode()


def _provider(monkeypatch, collector, **env: str):
    origin = f"http://127.0.0.1:{collector.server_address[1]}"
    for name in (
        "OTEL_EXPORTER_OTLP_HEADERS",
        "OTEL_EXPORTER_OTLP_HEADERS_REF",
        "OTEL_EXPORTER_OTLP_PUBLIC_KEY_REF",
        "OTEL_EXPORTER_OTLP_SECRET_KEY_REF",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LANGFUSE_HOST", origin)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr("opentelemetry.trace.set_tracer_provider", lambda _p: None)
    return telemetry._build_provider("arbora", f"{origin}/api/public/otel")


def _send(provider) -> None:
    provider.get_tracer("t").start_span("one").end()
    provider.force_flush()


@pytest.mark.spec("ARBORA-HOST-R008.1009")
def test_the_configured_langfuse_pair_signs_the_export_in(monkeypatch, collector):
    collector.expected = PAIR
    pair = {"LANGFUSE_PUBLIC_KEY": "pk-test", "LANGFUSE_SECRET_KEY": "sk-test"}
    provider = _provider(monkeypatch, collector, **pair)
    _send(provider)
    provider.shutdown()
    assert collector.seen == [PAIR]


@pytest.mark.spec("ARBORA-HOST-R008.1009")
def test_an_explicit_header_wins_over_the_configured_pair(monkeypatch, collector):
    collector.expected = "Bearer own"
    provider = _provider(
        monkeypatch,
        collector,
        OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer own",
        LANGFUSE_PUBLIC_KEY="pk-test",
        LANGFUSE_SECRET_KEY="sk-test",
    )
    _send(provider)
    provider.shutdown()
    assert collector.seen == ["Bearer own"]


@pytest.mark.spec("ARBORA-HOST-R008.1009")
def test_a_refused_export_is_reported_once_and_counted(monkeypatch, collector, caplog):
    from prometheus_client import REGISTRY

    def lost() -> float:
        name = "arbora_trace_export_failed_total"
        return REGISTRY.get_sample_value(name, {"status": "401"}) or 0.0

    before = lost()
    provider = _provider(monkeypatch, collector)
    collector.expected = "never"
    with caplog.at_level(logging.INFO):
        _send(provider)
        _send(provider)
        collector.expected = ""  # the collector accepts again
        _send(provider)
    provider.shutdown()
    refused = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(refused) == 1
    assert "host=127.0.0.1 status=401" in refused[0].getMessage()
    assert "trace export works again" in caplog.text
    assert lost() - before == 2
