"""The idempotency key of a call: which one a caller may send, and the one arbora derives."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from arbora.api.invoke.inner_calls import NESTED_KEY
from arbora.api.invoke.pipeline_services import _valid_key
from arbora.api.invoke.steps import RequestCaller
from arbora.api.registry import Effect, Idempotency
from arbora.core.claims import params_digest

__all__ = ["derived_fleet_key", "effect_key", "own_key", "usable_key"]


def effect_key(tenant: str, principal: str, op_id: str, *source: str) -> str:
    """The journal key of one call; for a confirmed one ``source`` names its plan."""
    raw = json.dumps(
        [tenant, principal, op_id, *source], ensure_ascii=False, separators=(",", ":")
    ).encode()
    return hashlib.sha256(raw).hexdigest()


def usable_key(key: Any) -> bool:
    """A caller's key, if any, is well formed and is not one that only arbora makes.

    The pipeline makes a ``plan:`` key when it dispatches a confirmed plan, and a handler
    of this process makes a ``nested:`` key for a call of its own.
    """
    return key is None or (
        _valid_key(key) and not key.startswith(("plan:", NESTED_KEY))
    )


def own_key(key: Any) -> bool:
    """The key of a call that a handler of this process makes."""
    return key is None or (_valid_key(key) and key.startswith(NESTED_KEY))


def derived_fleet_key(
    op: Any, arguments: Mapping[str, Any], caller: RequestCaller
) -> str | None:
    """A deterministic key for a keyless write ``fleet.call``, or ``None``.

    MCP clients send no idempotency key. A read-only child tool resolves to a
    READ and needs none. For a write, the key is derived from the verified
    caller, the target tool, the arguments and the request id, so a retry of
    the same request dedupes. A caller without a request id still has to
    supply a key.
    """
    request_id = caller.request_id
    if (
        op.id != "fleet.call"
        or op.effect != Effect.WRITE
        or op.idempotency == Idempotency.NATURAL
        or not isinstance(request_id, str)
        or not request_id
        or request_id == "unassigned"
    ):
        return None
    material = json.dumps(
        [
            caller.tenant,
            caller.principal,
            str(arguments.get("server", "")),
            str(arguments.get("tool", "")),
            params_digest(arguments),
            request_id,
        ],
        separators=(",", ":"),
    )
    return "derived:" + hashlib.sha256(material.encode()).hexdigest()
