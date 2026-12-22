"""The addresses that may receive arbora's service credential (ARBORA-FLEET-R101.21).

An operation can register a server or change its address. The credential follows only
the deployment: an address that the deployment's fleet file names. An address that came
through an operation gets none, whatever class its registration claims.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

__all__ = ["SETTING_HINT", "LoginNotSent", "bind_address_rule", "named_by_deployment"]

#: What an operator changes when a connector needs arbora's login.
SETTING_HINT = (
    "arbora's login is sent only to addresses that the deployment declares: "
    "add this server's url under mcpServers in mcp_config.json"
)


class LoginNotSent(RuntimeError):
    """A connector asked for a login that arbora does not send to its address."""

    def __init__(self) -> None:
        super().__init__(f"SERVICE_ADDRESS_UNDECLARED: {SETTING_HINT}")


#: Whether the deployment names an address; ``None`` in a process without a registry.
_rule: Callable[[str], bool] | None = None


def bind_address_rule(rule: Callable[[str], bool] | None) -> None:
    """Set the rule of the process; the server registry binds it with its view."""
    global _rule
    _rule = rule


def named_by_deployment(url: Any) -> bool:
    """Whether the deployment, and not an operation, names the address of ``url``.

    A process without a server registry has no operation that could name one: its
    addresses are the arguments of its launch.
    """
    return _rule is None or _rule(str(url))
