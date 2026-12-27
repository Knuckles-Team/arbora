"""Own connectors whose accepted, proven pack states a plain write (ARBORA-OPS-R867.24)."""

from __future__ import annotations

from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.declarations import Declarations

__all__ = ["stated_calls", "stated_packs"]


def stated_packs(*tools: tuple[str, str], evidence: str = "") -> Declarations:
    """What arbora holds of the servers in ``tools``: pairs of a server and its tool."""
    held = Declarations()
    for server in {server for server, _ in tools}:
        names = [tool for at, tool in tools if at == server]
        held.take_over(
            server,
            deployed=object(),
            declaration={"connector": server, "capabilities": []},
            effects=dict.fromkeys(names, "irreversible"),
            consequences=dict.fromkeys(names, ()),
            stated=dict.fromkeys(names, "write"),
            evidence=evidence,
        )
    return held


class _Proven(AskedCalls):
    def _proven(self, server: str) -> bool:
        return True


def stated_calls(*tools: tuple[str, str]) -> AskedCalls:
    """The rules of arbora while it holds a proof of the release of every server."""
    return _Proven(lambda _server: "", stated_packs(*tools))
