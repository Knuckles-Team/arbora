"""The single-tool invocation seam (ARBORA-CATALOG-PROJECTION-R005).

L2: ``arbora tools run`` invokes one tool through the served single-tool
invocation operation ``fleet.call``. The CLI adds no second invocation path and
never connects to a child directly. The idempotency key travels as a transport
header, the served result passes through unchanged, and a refusal prints its
typed code.

Universe: one invocable fixture tool (``m/tool/alpha``). Known-bad: a direct child
connection fails the seam audit — the run enters through ``fleet.call`` and nothing
else.
"""

from __future__ import annotations

import json

import pytest

from arbora.client import tools_cli
from arbora.client.http import OperationError
from arbora.core import environment
from tests.client._stub_transport import StubTransport, identity_reader

# spec: ARBORA-CATALOG-PROJECTION-R005

#: The declared universe: one invocable tool and its served call result.
RESULT: dict[str, object] = {"content": [{"type": "text", "text": "done"}]}


def _stub(answer: dict[str, object] = RESULT) -> StubTransport:
    return StubTransport({"fleet.call": answer})


@pytest.fixture(autouse=True)
def _configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(environment, "read_env", identity_reader())


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R005")
def test_run_enters_through_fleet_call(
    capsys: pytest.CaptureFixture[str],
) -> None:
    stub = _stub()
    assert tools_cli.main(["run", "m/tool/alpha", "--json", "{}"], transport=stub) == 0
    ((op_id, params, _headers),) = stub.calls
    # The run enters through the served single-tool invocation operation.
    assert op_id == "fleet.call"
    assert params == {"server": "m", "tool": "alpha", "arguments": {}}
    # The served result passes through unchanged; the CLI reshapes nothing.
    assert json.loads(capsys.readouterr().out) == RESULT


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R005")
def test_the_idempotency_key_travels_as_a_transport_header() -> None:
    stub = _stub()
    assert (
        tools_cli.main(
            ["run", "m/tool/alpha", "--json", "{}", "--idempotency-key", "key-1"],
            transport=stub,
        )
        == 0
    )
    ((_op, _params, headers),) = stub.calls
    assert headers == {"idempotency-key": "key-1"}


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R005")
def test_a_refusal_prints_its_code(capsys: pytest.CaptureFixture[str]) -> None:
    stub = StubTransport(errors={"fleet.call": OperationError("TOOL_REFUSED")})
    assert tools_cli.main(["run", "m/tool/alpha", "--json", "{}"], transport=stub) == 1
    assert json.loads(capsys.readouterr().err)["code"] == "TOOL_REFUSED"


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R005")
def test_a_non_tool_path_and_a_bad_timeout_are_usage_errors() -> None:
    stub = _stub()
    # A resource path has no served invocation seam here: a usage error.
    assert (
        tools_cli.main(["run", "m/resource/doc", "--json", "{}"], transport=stub) == 2
    )
    # The client timeout stays within [1, 330].
    assert (
        tools_cli.main(
            ["run", "m/tool/alpha", "--json", "{}", "--timeout", "0"], transport=stub
        )
        == 2
    )
    assert (
        tools_cli.main(
            ["run", "m/tool/alpha", "--json", "{}", "--timeout", "400"], transport=stub
        )
        == 2
    )
    # Arguments must be a JSON object.
    assert (
        tools_cli.main(["run", "m/tool/alpha", "--json", "not-json"], transport=stub)
        == 2
    )


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R005")
def test_the_run_timeout_bounds_the_built_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--timeout`` is the client bound of the run; without it, the transport default."""
    built: list[float] = []
    stub = _stub()

    def factory(base_url: str, token: str, timeout_s: float = 330.0) -> StubTransport:
        built.append(timeout_s)
        return stub

    monkeypatch.setattr(tools_cli, "HttpTransport", factory)
    run = ["run", "m/tool/alpha", "--json", "{}"]
    assert tools_cli.main([*run, "--timeout", "7"]) == 0
    assert tools_cli.main(run) == 0
    assert tools_cli.main(["list"]) != 2  # a non-run command keeps the default
    assert built == [7.0, 330.0, 330.0]


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R005")
def test_the_run_opens_no_second_invocation_path() -> None:
    """Known-bad: a direct child connection fails the seam audit."""
    stub = _stub()
    tools_cli.main(["run", "m/tool/alpha", "--json", "{}"], transport=stub)
    # Every interaction is the served fleet.call; no child-direct operation.
    assert [call[0] for call in stub.calls] == ["fleet.call"]
