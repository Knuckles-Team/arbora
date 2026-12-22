"""The sandbox serves the live city route on the sandbox Arbora (ARBORA-DEPLOY-R019.7)."""

from __future__ import annotations

import argparse
import os
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

import pytest

from arbora.deployment import sandbox
from arbora.identity.sandbox_principal import SandboxPrincipalRefusal
from arbora.mcp_server import composition
from arbora.mcp_server.sandbox_cli import CompositionEngine
from tests.deployment._sandbox_support import healthy_probes


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> CompositionEngine:
    monkeypatch.setattr(sandbox, "resolve_engine", lambda *a, **k: "pinned")
    monkeypatch.setattr(
        composition,
        "ensure_local_engine",
        lambda config, attachments: SimpleNamespace(address=f"127.0.0.1:{config.port}"),
    )
    monkeypatch.setattr(composition, "stand_down_engine", lambda *a: None)
    return CompositionEngine()


def _args(root: Path) -> argparse.Namespace:
    return argparse.Namespace(
        root=str(root),
        principal="operator",
        second_tenant_principal=None,
        port=19500,
        serving_port=19501,
        webui_port=19502,
    )


@pytest.mark.spec("ARBORA-DEPLOY-R019.7")
def test_the_city_route_is_fetched_after_arbora_is_ready_and_its_address_printed(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    fetched: list[str] = []

    def fetch(url: str) -> tuple[int | None, str]:
        fetched.append(url)
        return 200, '<!doctype html><div id="root"></div>'

    summary = sandbox.up(
        _args(tmp_path / "sandbox"),
        engine,
        hold=False,
        launcher=lambda command, environment: 1,
        probes=healthy_probes(fetch=fetch),
    )
    assert fetched == ["http://127.0.0.1:19502/apps/city"]
    assert summary["city"] == "http://127.0.0.1:19502/apps/city"
    # The one web UI is the co-service on its loopback port; no other web UI and no demo flag.
    assert summary["environment"]["ARBORA_WEBUI_PORT"] == "19502"
    assert not any("VITE_" in name or "MOCK" in name for name in summary["environment"])


@pytest.mark.spec("ARBORA-DEPLOY-R019.7")
@pytest.mark.parametrize(
    ("answer", "named"),
    [
        pytest.param((503, ""), "503", id="status-503"),
        pytest.param((404, "<html>"), "404", id="status-404"),
        pytest.param((200, "<html>not the shell</html>"), "200", id="no-page-shell"),
        pytest.param((None, ""), "no status", id="no-answer"),
    ],
)
def test_a_city_route_that_is_not_served_refuses_naming_the_status(
    tmp_path: Path,
    engine: CompositionEngine,
    answer: tuple[int | None, str],
    named: str,
) -> None:
    with pytest.raises(SandboxPrincipalRefusal) as refused:
        sandbox.up(
            _args(tmp_path / "sandbox"),
            engine,
            hold=False,
            launcher=lambda command, environment: 1,
            probes=healthy_probes(fetch=lambda url: answer),
        )
    assert refused.value.code == "SANDBOX_CITY_ROUTE_UNAVAILABLE"
    assert named in str(refused.value) and "/apps/city" in str(refused.value)


@pytest.mark.spec("ARBORA-DEPLOY-R019.7")
def test_the_demo_flag_never_reaches_a_process_the_sandbox_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VITE_CITY_SANDBOX", "1")
    seen: dict[str, str] = {}

    class _Popen:
        pid = 4242

        def __init__(self, command: Sequence[str], **kwargs: Mapping[str, str]) -> None:
            seen.update(kwargs["env"])

    monkeypatch.setattr(sandbox.subprocess, "Popen", _Popen)
    assert sandbox._launch(["true"], {"ARBORA_AUTH_MODE": "none"}) == 4242
    assert "VITE_CITY_SANDBOX" not in seen
    assert seen["ARBORA_AUTH_MODE"] == "none" and "PATH" in seen
    assert (
        os.environ["VITE_CITY_SANDBOX"] == "1"
    )  # the caller's own environment is untouched


SHELL = (
    '<!doctype html><link rel="stylesheet" href="/assets/index-1.css">'
    '<script type="module" src="/assets/index-1.js"></script>'
    '<link rel="icon" href="/icon.svg"><script src="//elsewhere.example/x.js"></script>'
    '<div id="root"></div>'
)
ORIGIN = "http://127.0.0.1:19502"


@pytest.mark.spec("ARBORA-DEPLOY-R019.7")
def test_up_loads_the_page_as_a_browser_does() -> None:
    asked: list[tuple[str, str, str | None]] = []

    def browse(url: str, origin: str, body: str | None) -> tuple[int | None, str]:
        asked.append((url, origin, body))
        return 200, ""

    probes = healthy_probes(fetch=lambda url: (200, SHELL), browse=browse)
    assert sandbox.start_web_ui(19502, probes) == f"{ORIGIN}/apps/city"
    assert [(url, origin) for url, origin, _ in asked] == [
        (f"{ORIGIN}/assets/index-1.css", ORIGIN),
        (f"{ORIGIN}/assets/index-1.js", ORIGIN),
        (f"{ORIGIN}/api/apps/city/invoke", ORIGIN),
    ]
    assert [body is None for _, _, body in asked] == [True, True, False]


@pytest.mark.spec("ARBORA-DEPLOY-R019.7")
@pytest.mark.parametrize("path", ["/assets/index-1.js", "/api/apps/city/invoke"])
@pytest.mark.parametrize("status", [403, 503, None])
def test_a_page_that_a_browser_cannot_load_refuses_naming_the_request(
    path: str, status: int | None
) -> None:
    probes = healthy_probes(
        fetch=lambda url: (200, SHELL),
        browse=lambda url, origin, body: (status if url.endswith(path) else 200, ""),
    )
    with pytest.raises(SandboxPrincipalRefusal) as refused:
        sandbox.start_web_ui(19502, probes)
    assert refused.value.code == "SANDBOX_CITY_ROUTE_UNAVAILABLE"
    assert path in str(refused.value) and str(status or "no status") in str(
        refused.value
    )


@pytest.mark.spec("ARBORA-DEPLOY-R019.7")
def test_the_page_proof_waits_for_a_city_that_is_still_starting() -> None:
    answers = [None, 503, 200]
    probes = healthy_probes(
        fetch=lambda url: (200, '<div id="root"></div>'),
        browse=lambda url, origin, body: (answers.pop(0), ""),
        timeout_s=30.0,
    )
    assert sandbox.start_web_ui(19502, probes) == f"{ORIGIN}/apps/city"
    assert answers == []


@pytest.mark.spec("ARBORA-DEPLOY-R019.7")
def test_the_page_proof_sends_the_headers_of_a_browser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[urllib.request.Request] = []

    def urlopen(request: urllib.request.Request, timeout: float) -> None:
        sent.append(request)
        raise urllib.error.HTTPError(request.full_url, 403, "refused", Message(), None)

    monkeypatch.setattr(sandbox.urllib.request, "urlopen", urlopen)
    assert sandbox._browser_request(f"{ORIGIN}/x", ORIGIN, "{}") == (403, "")
    assert sent[0].get_method() == "POST"
    assert sent[0].get_header("Origin") == ORIGIN
    assert sent[0].get_header("Sec-fetch-site") == "same-origin"
