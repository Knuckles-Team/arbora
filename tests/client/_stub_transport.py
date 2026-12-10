"""A stub transport for the ``arbora tools`` console-client tests.

The console surface is a thin client over :class:`~arbora.client.http.HttpTransport`.
These tests drive it against this stub, which records every ``invoke`` and answers
from a canned table, so a test can assert the operation, the params, the transport
headers and the exit code without a network. The stub answers the registry-digest
check of :mod:`arbora.client.tools_cli` by stamping the real client digest unless a
test asks for a mismatch.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from arbora.client._models import registry_digest
from arbora.client.http import HttpTransport, OperationError
from arbora.core import environment

#: The identity-path names of a configured client (R004.2).
IDENTITY = {"ARBORA_URL": "https://served.example", "ARBORA_TOKEN": "fixture-token"}


def identity_reader(
    values: Mapping[str, str] = IDENTITY,
) -> Callable[..., Any]:
    """A reader of the declared environment accessor that answers ``values``.

    The identity names answer from ``values`` (an absent name answers the
    caller's fallback, as an unset variable does); every other name reads
    through the real accessor. Tests install it in place of mutating the
    process environment.
    """
    real = environment.read_env

    def read(name: str, *fallback: Any) -> Any:
        if name in IDENTITY:
            return values.get(name) or (fallback[0] if fallback else None)
        return real(name, *fallback)

    return read


class StubTransport(HttpTransport):
    """Record every invoke; answer from ``routes`` or raise ``errors``.

    The stub IS an :class:`~arbora.client.http.HttpTransport`, so the console
    seam's ``HttpTransport | None`` parameter takes it with real types and no
    suppression: it overrides ``invoke`` to answer from the canned table
    without a network. The base constructor is deliberately not run — the
    stub overrides the only transport method the client calls, and the inert
    base state (URL, bearer, httpx transport) is never read.
    """

    def __init__(
        self,
        routes: Mapping[str, Any] | None = None,
        *,
        errors: Mapping[str, OperationError] | None = None,
        digest_mismatch: bool = False,
    ) -> None:
        self.routes = dict(routes or {})
        self.errors = dict(errors or {})
        self.digest_mismatch = digest_mismatch
        self.calls: list[tuple[str, dict[str, Any], Mapping[str, str] | None]] = []

    async def invoke(
        self,
        op_id: str,
        params: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
    ) -> Mapping[str, Any]:
        self.calls.append((op_id, dict(params), headers))
        error = self.errors.get(op_id)
        if error is not None:
            raise error
        answer = self.routes.get(op_id, {"items": [], "next_cursor": None})
        if callable(answer):
            answer = answer(dict(params), headers)
        digest = "mismatch" if self.digest_mismatch else registry_digest()
        return {
            "ok": True,
            "result": {"value": answer},
            "meta": {"registry_digest": digest},
        }

    def called(self, op_id: str) -> bool:
        return any(call[0] == op_id for call in self.calls)
