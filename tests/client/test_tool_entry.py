"""Tools run as commands (ARBORA-CATALOG-PROJECTION-R008.3).

L2: a mounted tool file is an executable launcher naming
``arbora tools exec``; this test drives the ``exec`` subcommand through the
console entry against a stub transport. The tool's served input schema is
read through the member-scoped catalog search ``describe`` uses; one named
option per schema property builds the arguments, ``--json`` passes the raw
object, and the run enters ``fleet.call`` only, through the seam ``run``
shares.

Universe: one member ``m`` serving one tool with integer, boolean, array and
required properties. Every known-bad case asserts zero ``fleet.call`` calls:
a missing required property, mixed ``--json`` and a changed fingerprint each
refuse before any call.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.client import tool_entry, tools_cli
from tests.client._stub_transport import StubTransport, identity_reader

# spec: ARBORA-CATALOG-PROJECTION-R008.3

#: The stated universe's tool: integer, boolean, array, enum, object and a
#: required property, with a served schema fingerprint.
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "count": {"type": "integer", "description": "how many"},
        "flag": {"type": "boolean", "description": "a flag"},
        "tags": {
            "type": "array",
            "items": {"type": "string"},
            "description": "the tags",
        },
        "mode": {"type": "string", "enum": ["fast", "slow"], "description": "speed"},
        "extra": {"type": "object", "description": "other values"},
    },
    "required": ["count"],
}

#: A tool whose properties are named ``help`` and ``json``: reachable only
#: through ``--json`` (R008.3).
RESERVED_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "help": {"type": "string", "description": "a property named help"},
        "json": {"type": "string", "description": "a property named json"},
        "note": {"type": "string", "description": "a note"},
    },
}


def _routes(
    schema: dict[str, Any], fingerprint: str, name: str = "alpha"
) -> dict[str, Any]:
    """The stub routes: the member-scoped search the ``exec`` read uses."""
    item = {
        "id": f"fleet:tool:m/{name}",
        "server": "m",
        "kind": "tool",
        "name": name,
        "description": "a tool",
        "schema_fingerprint": fingerprint,
        "input_schema": schema,
    }
    return {
        "fleet.catalog.search": {
            "items": [item],
            "ranking": {"source": "engine"},
            "next_cursor": None,
            "servers": [],
        },
        "fleet.call": {"content": [{"type": "text", "text": "done"}]},
    }


def _exec(stub: StubTransport, argv: list[str]) -> int:
    """One ``arbora tools exec`` invocation through the console entry."""
    return tools_cli.main(argv, transport=stub, read=identity_reader())


def _call_arguments(stub: StubTransport) -> list[dict[str, Any]]:
    """The ``fleet.call`` params the stub recorded, in order."""
    return [params for op, params, _ in stub.calls if op == "fleet.call"]


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R008.3")
def test_a_tool_file_runs_as_a_command_through_fleet_call(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The launcher names the console command and pins the served fingerprint.
    launcher = tool_entry.tool_launcher("m/tool/alpha", "sha256:alpha")
    assert (
        "arbora tools exec --expect-fingerprint sha256:alpha m/tool/alpha" in launcher
    )

    # Named options: one option per schema property, typed by its JSON type.
    stub = StubTransport(_routes(SCHEMA, "sha256:alpha"))
    assert (
        _exec(
            stub,
            [
                "exec",
                "--expect-fingerprint",
                "sha256:alpha",
                "m/tool/alpha",
                "--count",
                "3",
                "--flag",
                "--tags",
                "a",
                "--tags",
                "b",
                "--mode",
                "fast",
                "--extra",
                '{"k": 1}',
            ],
        )
        == 0
    )
    capsys.readouterr()
    assert _call_arguments(stub) == [
        {
            "server": "m",
            "tool": "alpha",
            "arguments": {
                "count": 3,
                "flag": True,
                "tags": ["a", "b"],
                "mode": "fast",
                "extra": {"k": 1},
            },
        }
    ]

    # A boolean refuses its false half through --no-x.
    stub = StubTransport(_routes(SCHEMA, "sha256:alpha"))
    assert _exec(stub, ["exec", "m/tool/alpha", "--count", "1", "--no-flag"]) == 0
    capsys.readouterr()
    assert _call_arguments(stub)[0]["arguments"] == {"count": 1, "flag": False}

    # --json passes the raw arguments object instead.
    stub = StubTransport(_routes(SCHEMA, "sha256:alpha"))
    assert _exec(stub, ["exec", "m/tool/alpha", "--json", '{"count": 9}']) == 0
    capsys.readouterr()
    assert _call_arguments(stub)[0]["arguments"] == {"count": 9}

    # --help prints the property descriptions and the required set; no call.
    stub = StubTransport(_routes(SCHEMA, "sha256:alpha"))
    assert _exec(stub, ["exec", "m/tool/alpha", "--help"]) == 0
    out, _err = capsys.readouterr()
    assert "how many" in out
    assert "required properties: count" in out
    assert not _call_arguments(stub)

    # Known-bad: a missing required property refuses with zero calls.
    stub = StubTransport(_routes(SCHEMA, "sha256:alpha"))
    assert _exec(stub, ["exec", "m/tool/alpha"]) == 2
    assert "count" in capsys.readouterr().err
    assert not _call_arguments(stub)

    # Known-bad: mixed --json and named options refuse with zero calls.
    stub = StubTransport(_routes(SCHEMA, "sha256:alpha"))
    assert _exec(stub, ["exec", "m/tool/alpha", "--json", "{}", "--count", "1"]) == 2
    assert not _call_arguments(stub)
    capsys.readouterr()

    # Known-bad: a changed fingerprint refuses with zero calls, exit 4.
    stub = StubTransport(_routes(SCHEMA, "sha256:alpha"))
    assert (
        _exec(
            stub,
            [
                "exec",
                "--expect-fingerprint",
                "sha256:changed",
                "m/tool/alpha",
                "--count",
                "1",
            ],
        )
        == 4
    )
    assert json.loads(capsys.readouterr().err)["code"] == "SCHEMA_FINGERPRINT_MISMATCH"
    assert not _call_arguments(stub)

    # An unknown option and an out-of-choices enum refuse with zero calls.
    stub = StubTransport(_routes(SCHEMA, "sha256:alpha"))
    assert _exec(stub, ["exec", "m/tool/alpha", "--count", "1", "--nope"]) == 2
    assert not _call_arguments(stub)
    stub = StubTransport(_routes(SCHEMA, "sha256:alpha"))
    assert _exec(stub, ["exec", "m/tool/alpha", "--count", "1", "--mode", "warp"]) == 2
    assert not _call_arguments(stub)

    # A property named help or json is reachable only through --json.
    stub = StubTransport(_routes(RESERVED_SCHEMA, "sha256:reserved", name="reserved"))
    assert (
        _exec(
            stub,
            [
                "exec",
                "m/tool/reserved",
                "--json",
                '{"help": "h", "json": "j", "note": "n"}',
            ],
        )
        == 0
    )
    capsys.readouterr()
    assert _call_arguments(stub)[0]["arguments"] == {
        "help": "h",
        "json": "j",
        "note": "n",
    }
    stub = StubTransport(_routes(RESERVED_SCHEMA, "sha256:reserved", name="reserved"))
    assert _exec(stub, ["exec", "m/tool/reserved", "--note", "x"]) == 0
    capsys.readouterr()
    assert _call_arguments(stub)[0]["arguments"] == {"note": "x"}
