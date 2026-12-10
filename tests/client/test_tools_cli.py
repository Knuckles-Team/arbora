"""The ``arbora tools`` console surface and its exit codes (ARBORA-CATALOG-PROJECTION R004/R004.1).

L2: the console surface is a thin client over served operations. The rollup test
drives all four subcommands through the real console entry
(:func:`arbora.console.main`) against a stub transport; the exit-code test drives
each exit class and asserts ``--json`` prints the served envelope byte-for-byte
after the registry-digest check (ARBORA-OPS-R025.1).

Universe: the R002 fixture — one member ``m`` serving tools and resources. The
stub transport answers the served reads; a test that let the CLI reshape a success
payload fails the byte-equality assertion.
"""

from __future__ import annotations

import json
import sys
from typing import Any

import pytest

from arbora.client import tools_cli
from arbora.client.http import OperationError
from arbora.core import environment
from tests.client._stub_transport import StubTransport, identity_reader

# spec: ARBORA-CATALOG-PROJECTION-R004
# spec: ARBORA-CATALOG-PROJECTION-R004.1

#: The declared universe: one member ``m`` serving two tools and one resource.
LIST_PAGE: dict[str, Any] = {
    "items": [
        {"id": "fleet:tool:m/alpha", "server": "m", "kind": "tool", "name": "alpha"},
        {"id": "fleet:tool:m/beta", "server": "m", "kind": "tool", "name": "beta"},
        {
            "id": "fleet:resource:m/doc",
            "server": "m",
            "kind": "resource",
            "name": "doc",
        },
    ],
    "next_cursor": None,
    "servers": [],
}

SEARCH_PAGE: dict[str, Any] = {
    "items": [
        {
            "id": "fleet:tool:m/alpha",
            "kind": "tool",
            "name": "alpha",
            "description": "an alpha tool",
            "server": "m",
        }
    ],
    "ranking": {"source": "engine"},
    "next_cursor": None,
    "servers": [],
}


def _routes() -> dict[str, Any]:
    return {
        "fleet.catalog.list": LIST_PAGE,
        "fleet.catalog.search": SEARCH_PAGE,
        "fleet.call": {"content": [{"type": "text", "text": "done"}]},
    }


def _run_console(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    stub: StubTransport,
) -> tuple[int, str, str]:
    """Drive the real console entry with the stub transport installed."""
    monkeypatch.setattr(environment, "read_env", identity_reader())
    monkeypatch.setattr(
        tools_cli, "HttpTransport", lambda base_url, token, timeout_s=330.0: stub
    )
    monkeypatch.setattr(sys, "argv", ["arbora", *args])
    from arbora.console import main as console_main

    code = 0
    try:
        console_main()
    except SystemExit as exit_:
        code = exit_.code if isinstance(exit_.code, int) else 0
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R004")
def test_all_four_subcommands_at_the_console_entry(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stub = StubTransport(_routes())

    code, out, _err = _run_console(monkeypatch, capsys, ["tools", "list"], stub)
    assert code == 0
    assert stub.called("fleet.catalog.list")
    # Human output: one line per entry — path, kind, name.
    assert "m/resource/doc\tresource\tdoc" in out
    assert "m/tool/alpha\ttool\talpha" in out

    code, out, _err = _run_console(
        monkeypatch, capsys, ["tools", "search", "alpha"], stub
    )
    assert code == 0
    assert stub.called("fleet.catalog.search")
    assert "m/tool/alpha" in out

    code, out, _err = _run_console(
        monkeypatch, capsys, ["tools", "describe", "m/tool/alpha"], stub
    )
    assert code == 0
    # The tool detail read is the member-scoped catalog search.
    assert stub.called("fleet.catalog.search")

    code, out, _err = _run_console(
        monkeypatch,
        capsys,
        ["tools", "run", "m/tool/alpha", "--json", "{}"],
        stub,
    )
    assert code == 0
    assert stub.called("fleet.call")
    assert json.loads(out) == {"content": [{"type": "text", "text": "done"}]}


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R004.1")
def test_exit_codes_and_json_envelopes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(environment, "read_env", identity_reader())

    # Exit 0: success.
    ok = StubTransport(_routes())
    assert tools_cli.main(["list"], transport=ok) == 0

    # Exit 1: a served refusal prints its typed code.
    refused = StubTransport(errors={"fleet.catalog.list": OperationError("NOT_FOUND")})
    code = tools_cli.main(["list"], transport=refused)
    assert code == 1
    assert json.loads(capsys.readouterr().err)["code"] == "NOT_FOUND"

    # Exit 2: a usage error (no subcommand).
    assert tools_cli.main([], transport=StubTransport(_routes())) == 2
    # Exit 2: a usage error (limit outside the served bound).
    assert (
        tools_cli.main(["list", "--limit", "999"], transport=StubTransport(_routes()))
        == 2
    )

    # Exit 3: authentication failure (missing token, zero transport calls).
    monkeypatch.setattr(
        environment,
        "read_env",
        identity_reader({"ARBORA_URL": "https://served.example"}),
    )
    auth_stub = StubTransport(_routes())
    assert tools_cli.main(["list"], transport=auth_stub) == 3
    assert auth_stub.calls == []
    assert "UNAUTHENTICATED" in capsys.readouterr().err
    monkeypatch.setattr(environment, "read_env", identity_reader())

    # Exit 4: unavailable.
    down = StubTransport(errors={"fleet.catalog.list": OperationError("UNAVAILABLE")})
    assert tools_cli.main(["list"], transport=down) == 4

    # Exit 4: registry-digest mismatch.
    wrong = StubTransport(_routes(), digest_mismatch=True)
    assert tools_cli.main(["list"], transport=wrong) == 4
    assert "REGISTRY_DIGEST_MISMATCH" in capsys.readouterr().err

    # --json prints the served envelope byte-for-byte after the digest check.
    envelope_route = StubTransport(_routes())
    assert tools_cli.main(["list", "--json"], transport=envelope_route) == 0
    printed = capsys.readouterr().out
    expected = json.dumps(
        {
            "ok": True,
            "result": {"value": LIST_PAGE},
            "meta": {"registry_digest": _digest()},
        }
    )
    assert printed.strip() == expected
    # Known-bad: a reshaped success payload would not equal the served envelope.
    assert json.loads(printed) == json.loads(expected)


def _digest() -> str:
    from arbora.client._models import registry_digest

    return registry_digest()


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R004.1")
def test_describe_pages_past_the_first_page_of_tools(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A tool on the member's second page is described, never answered NOT_FOUND."""
    monkeypatch.setattr(environment, "read_env", identity_reader())
    # Universe: member ``m`` serves 101 tools over two pages; the target is last.
    first = [
        {
            "id": f"fleet:tool:m/t{i:03d}",
            "server": "m",
            "kind": "tool",
            "name": f"t{i:03d}",
        }
        for i in range(100)
    ]
    target = {
        "id": "fleet:tool:m/zeta",
        "server": "m",
        "kind": "tool",
        "name": "zeta",
        "schema_fingerprint": "sha256:zeta",
        "input_schema": {"type": "object"},
    }

    def pages(params: dict[str, Any], _headers: Any) -> dict[str, Any]:
        if params.get("cursor") is None:
            return {"items": first, "next_cursor": "page-2", "servers": []}
        assert params["cursor"] == "page-2"
        return {"items": [target], "next_cursor": None, "servers": []}

    stub = StubTransport({"fleet.catalog.search": pages})
    assert tools_cli.main(["describe", "m/tool/zeta"], transport=stub) == 0
    assert "sha256:zeta" in capsys.readouterr().out
    assert [call[1].get("cursor") for call in stub.calls] == [None, "page-2"]

    # A tool absent from every page is NOT_FOUND only after the pages end.
    stub = StubTransport({"fleet.catalog.search": pages})
    assert tools_cli.main(["describe", "m/tool/absent"], transport=stub) == 1
    assert len(stub.calls) == 2
    assert "NOT_FOUND" in capsys.readouterr().err

    # Known-bad: a continuation that repeats refuses instead of looping.
    def looping(params: dict[str, Any], _headers: Any) -> dict[str, Any]:
        return {"items": first, "next_cursor": "same", "servers": []}

    stub = StubTransport({"fleet.catalog.search": looping})
    assert tools_cli.main(["describe", "m/tool/zeta"], transport=stub) == 4
    assert len(stub.calls) == 2
