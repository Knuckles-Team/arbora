#!/usr/bin/env python3
"""Record what a connector declares and serves, for the tests that consume its capabilities.

Run it with the interpreter of the venue connector's environment:

    python scripts/record_connector_surface.py --connector emerald_exchange \
        --prefix venue. --out tests/finance/venue_recording.json

The recording holds the connector's own capability claims whose id starts with ``--prefix`` (its typed
``DECLARATION``) and, for each tool they name, the parameters and required parameters
the connector's built server lists. the test data modules read it and nothing else, and
``tests/finance/test_venue_recording.py`` fails when the file was
edited by hand: its ``digest`` must match its content, so the only way to change it is to
run this script against the connector.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import sys
from pathlib import Path
from typing import Any


def digest(body: dict[str, Any]) -> str:
    """The sha256 of the recording's content, without its own digest."""
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def record(connector: str, prefix: str) -> dict[str, Any]:
    """The recording of the installed connector package ``connector``, claims under ``prefix``."""
    from scion_sdk.connector import build_server
    from scion_sdk.mcp.tool_surface import registered_tools

    declared = importlib.import_module(f"{connector}.connector_declaration").DECLARATION
    claims = [
        claim.model_dump(exclude_defaults=True, exclude_none=True, mode="json")
        for claim in declared.capabilities
        if claim.id.startswith(prefix)
    ]
    tools = registered_tools(
        build_server(connector, command_args=["--transport", "stdio"])[1]
    )
    served: dict[str, dict[str, list[str]]] = {}
    for claim in claims:
        name = claim.get("tool")
        if name is None:
            continue
        schema = getattr(tools[name], "parameters", None) or {}
        served[name] = {
            "params": sorted(schema.get("properties") or {}),
            "required": sorted(schema.get("required") or []),
        }
    body = {"connector": connector, "capabilities": claims, "served": served}
    return {**body, "digest": digest(body)}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--connector", required=True)
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--out", required=True, type=Path)
    arguments = parser.parse_args(argv)
    arguments.out.write_text(
        json.dumps(
            record(arguments.connector, arguments.prefix), indent=2, sort_keys=True
        )
        + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
