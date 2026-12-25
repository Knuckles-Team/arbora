"""Notes who sends the statements about connector packs, in every process of a stack.

The folder with this module as ``sitecustomize`` stands first on ``PYTHONPATH``. A note
holds the claims that the client signs for the engine at that moment, so it says who
arrives there and not who was meant to. The request itself is sent unchanged.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

NOTES = Path(__file__).with_name("catalog-writes.jsonl")


def _note(client: Any, request: Any, failed: str) -> None:
    # Without sign-in the client has no identity that it could send.
    unsigned = getattr(client, "authenticated", None) is False
    claims = {} if unsigned else client._effective_verified_context()
    row = {
        "command": Path(sys.argv[0]).name,
        "agent": claims.get("agent_id"),
        "principal": claims.get("principal"),
        "connectors": [one["connector"] for one in request["statements"]],
        "failed": failed,
    }
    with NOTES.open("a", encoding="utf-8") as notes:
        notes.write(json.dumps(row) + "\n")


def _watch(client_type: Any) -> None:
    send = client_type._send

    async def noted(
        self: Any, method: str, params: Any = None, *rest: Any, **more: Any
    ) -> Any:
        op = (params or {}).get("op") if method == "ConnectorPack" else None
        if not isinstance(op, dict) or op.get("op") != "describe":
            return await send(self, method, params, *rest, **more)
        failed = "the engine did not answer"
        try:
            answer = await send(self, method, params, *rest, **more)
            failed = ""
            return answer
        except Exception as fault:
            failed = str(fault)
            raise
        finally:
            _note(self, op["request"], failed)

    client_type._send = noted


try:
    from medulla.client import MedullaClient
except ImportError:  # a connector of the stack has no engine client
    pass
else:
    _watch(MedullaClient)
