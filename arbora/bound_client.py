"""An engine client that speaks for nobody until somebody says for whom.

One transport client serves many callers. The client of the engine package falls back to
the claims of whoever connected it, so a forgotten binding would send a request with the
authority of another person. The clients of the pool refuse such a request instead.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from medulla.client import MedullaClient

from arbora.core.effect_left import (
    EngineRequestInvalid,
    changes_data,
    mark_change_left,
)

__all__ = ["BoundClaimsClient", "UnboundClaimsError", "requiring_claims"]


class UnboundClaimsError(RuntimeError):
    """A request was sent on a shared client without the claims of its caller.

    It is a fault of arbora and no refusal of the caller, whose rights play no part in it.
    """

    def __init__(self) -> None:
        super().__init__("the shared engine client has no bound claims")


class BoundClaimsClient(MedullaClient):
    """The engine client without its fallback to the claims of the first connection.

    Both overridden methods resolve the claims of a request, one for the transport and
    one for the signed envelope.
    """

    def _require_bound(self) -> None:
        if self.authenticated and self._verified_context_override.get() is None:
            raise UnboundClaimsError

    def _effective_verified_context(self) -> Any:
        self._require_bound()
        return super()._effective_verified_context()

    def _capture_verified_binding(self, required: str | None) -> Any:
        self._require_bound()
        return super()._capture_verified_binding(required)

    def _send_payload_builder(self, method: str) -> Any:
        """The same builder; what it refuses to build is named as never sent."""
        build = super()._send_payload_builder(method)

        async def checked(*args: Any, **asked: Any) -> Any:
            try:
                return await build(*args, **asked)
            except (TypeError, ValueError) as fault:
                raise EngineRequestInvalid(method, str(fault)) from fault

        return checked

    async def _roundtrip(self, payload: Any, *, method: str, **asked: Any) -> Any:
        if changes_data(method):
            mark_change_left()
        return await super()._roundtrip(payload, method=method, **asked)


def requiring_claims(connect: Callable[..., Any]) -> Callable[..., Any]:
    """The same connection, by a client that needs bound claims for each request.

    Another way to connect is taken only when its client needs them too.
    """
    engines_own = getattr(MedullaClient.connect, "__func__", None)
    if getattr(connect, "__func__", None) is engines_own:
        return BoundClaimsClient.connect

    async def checked(*args: Any, **asked: Any) -> Any:
        client = await connect(*args, **asked)
        if isinstance(client, MedullaClient) and not isinstance(
            client, BoundClaimsClient
        ):
            await client.close()
            raise UnboundClaimsError
        return client

    return checked
