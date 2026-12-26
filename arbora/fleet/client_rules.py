"""The rules for a client that opens a server itself (ARBORA-FLEET-R101.60, R077.2).

The harness can hold a toolset or a session of a server. The server may be registered here,
and then it keeps its rules, however the caller spells its address and whatever the
caller's own configuration says: an external one and one that is switched off are not
opened, and a tool that the fleet file switches off is neither listed nor called.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from arbora.fleet.child_send import ToolSwitchedOff
from arbora.fleet.client_config import Serves, first_names, rule_of, servers_of
from arbora.fleet.server_class import (
    ServerClass,
    ServerClassConflict,
    policy_for_launch,
    policy_for_url,
)

__all__ = [
    "ClientRules",
    "require_direct",
    "rules_of_address",
    "rules_of_mapping",
    "server_rule",
]

_EXTERNAL = "an external server is reached through fleet.call"
_NOT_CALLABLE = "this server is registered here and is not callable"


def require_direct(policy: Any) -> Any:
    """``policy`` of a server that a client may open itself.

    Such a client hands every tool to a model and asks nobody before a call.

    Raises:
        ServerClassConflict: the server is external, or a registered one that is off.
    """
    if policy.server_class is ServerClass.EXTERNAL:
        raise ServerClassConflict("toolset", _EXTERNAL)
    if policy.registration is not None and not policy.callable:
        raise ServerClassConflict("toolset", _NOT_CALLABLE)
    return policy


@dataclass(frozen=True, slots=True)
class _ServerRule:
    """What holds for the tools of one server, by the names that the server gives them."""

    allows: tuple[Serves, ...]
    unasked: Any
    prefix: str = ""
    names: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))

    def own(self, tool: str) -> str:
        """The name that the server gave to ``tool``."""
        short = tool.removeprefix(self.prefix)
        return self.names.get(short, short)

    def serves(self, tool: str) -> bool:
        return all(allows(self.own(tool)) for allows in self.allows)


@dataclass(frozen=True, slots=True)
class ClientRules:
    """The rules of all servers of one client.

    A client of more than one server puts the server's name before each tool. Where two
    servers fit a name, the rules of both hold.
    """

    servers: tuple[_ServerRule, ...]

    def _of(self, tool: str) -> tuple[_ServerRule, ...]:
        fitting = tuple(one for one in self.servers if tool.startswith(one.prefix))
        return fitting or self.servers

    def serves(self, tool: str) -> bool:
        """Whether the deployment and the caller's configuration let ``tool`` be used."""
        return all(one.serves(tool) for one in self._of(tool))

    def require(self, listed: Iterable[Any], tool: str, arguments: Any) -> None:
        """Refuse a call of a switched-off tool, and one that a person would be asked for.

        Raises:
            ToolSwitchedOff: the tool is switched off.
            FleetRefusal: nobody can be asked here.
        """
        if not self.serves(tool):
            raise ToolSwitchedOff
        named = tuple(listed)
        for one in self._of(tool):
            one.unasked.require(named, tool, arguments, own=one.own(tool))


def _unasked(server: str, config: Any, declarations: Any) -> Any:
    from arbora.fleet.unasked_call import UnaskedCalls

    return UnaskedCalls(server, config, declarations)


def server_rule(
    policy: Any,
    config: Any,
    declarations: Any,
    *,
    name: str = "",
    entry: Mapping[str, Any] = MappingProxyType({}),
    prefix: str = "",
) -> _ServerRule:
    """The rule of the fleet for a registered server, beside the one of its ``entry``."""
    known = policy.registration
    said = [entry] if known is None else [known.child_config(), entry]
    return _ServerRule(
        tuple(map(rule_of, said)),
        _unasked(name if known is None else known.name, config, declarations),
        prefix,
        first_names(entry),
    )


def rules_of_address(policy: Any, config: Any, declarations: Any) -> ClientRules:
    """The rules of a client that has one address or one launched server."""
    return ClientRules((server_rule(policy, config, declarations),))


def _policy_of(entry: Any) -> Any:
    """The class of the server of one entry; what can not be read is refused at opening."""
    given = entry if isinstance(entry, Mapping) else {}
    if url := given.get("url"):
        return policy_for_url(str(url))
    args = given.get("args")
    launched = args if isinstance(args, list | tuple) else ()
    return policy_for_launch(str(given.get("command", "")), launched)


def rules_of_mapping(
    target: Mapping[str, Any], config: Any, declarations: Any
) -> ClientRules:
    """The rules of a client that has every server of an ``mcpServers`` mapping.

    Raises:
        ServerClassConflict: the mapping names a server that is only for ``fleet.call``.
        ValueError: a switch has a value that arbora can not use.
    """
    servers = servers_of(target)
    return ClientRules(
        tuple(
            server_rule(
                require_direct(_policy_of(entry)),
                config,
                declarations,
                name=name,
                entry=entry,
                prefix="" if len(servers) == 1 else f"{name}_",
            )
            for name, entry in servers.items()
        )
    )
