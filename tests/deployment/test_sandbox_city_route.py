"""The sandbox starts overstory with the live city route on the sandbox Arbora (R019.7)."""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

from arbora.deployment import sandbox
from arbora.identity.sandbox_principal import SandboxPrincipalRefusal
from tests.deployment.sandbox_stack import A2A_SKIP, CITY_PAGE


def _answer(status: int, body: str, fetched: list[str]) -> sandbox.Fetch:
    def fetch(url: str, timeout: float) -> tuple[int, str]:
        fetched.append(url)
        return status, body

    return fetch


@pytest.mark.spec("ARBORA-DEPLOY-R019.7")
def test_the_city_route_must_answer_the_page_shell_and_never_the_demo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetched: list[str] = []
    assert sandbox.start_web_ui(19102, _answer(200, CITY_PAGE, fetched)) == (
        "http://127.0.0.1:19102/apps/city"
    )
    assert fetched == ["http://127.0.0.1:19102/apps/city"]
    for status, body, shown in [
        (503, CITY_PAGE, "answered 503"),
        (0, "", "answered no answer"),
        (200, "<html>sign in</html>", "without the page shell"),
    ]:
        with pytest.raises(SandboxPrincipalRefusal) as refused:
            sandbox.start_web_ui(19102, _answer(status, body, fetched))
        assert refused.value.code == "SANDBOX_CITY_ROUTE_UNAVAILABLE"
        assert shown in str(refused.value)

    # The demo flag of OVERSTORY-CITYHOST-R001.1 never reaches the serving process.
    monkeypatch.setenv(sandbox.CITY_DEMO_FLAG, "1")
    rendered = sandbox.render_sandbox(engine_port=19100, webui_port=19102)
    environment = sandbox.child_environment(rendered["environment"], tmp_path)
    assert sandbox.CITY_DEMO_FLAG not in environment
    assert environment["WEBUI_AUTH_MODE"] == "none"
    assert environment["ENABLE_WEB_UI"] == "true"


@pytest.mark.real_boot
@pytest.mark.timeout(600)
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="boots the real stack")
@pytest.mark.spec("ARBORA-DEPLOY-R019.7")
@pytest.mark.skip(reason=A2A_SKIP)
def test_up_serves_the_city_route_on_the_sandbox_arbora(tmp_path: Path) -> None:
    from tests.deployment.sandbox_stack import booted_sandbox

    with booted_sandbox(tmp_path / "sandbox", sandbox._free_port()) as (_, summary):
        response = httpx.get(str(summary["city"]), timeout=30.0)
        assert response.status_code == 200
        assert sandbox.CITY_SHELL in response.text
        # The host gateway answers an allowlisted read from the sandbox Arbora.
        invoked = httpx.post(
            f"http://{summary['webui']}/api/apps/city/invoke",
            json={"op": "fleet.catalog.list", "params": {"limit": 1}},
            headers={"X-Requested-With": "overstory"},
            timeout=30.0,
        )
        assert invoked.status_code == 200, invoked.text
