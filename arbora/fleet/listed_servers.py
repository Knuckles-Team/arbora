"""The servers that the operator lists by name.

``FLEET_ALWAYS_ASK`` (ARBORA-OPS-R918.28) and ``FLEET_PAYMENT_SERVERS`` (ARBORA-OPS-R918.61).
"""

from __future__ import annotations

from typing import Any, Literal

from arbora.api.invoke.action_class import DIRECT_CALL_REQUIRED

__all__ = ["always_ask", "is_payment_server", "require_direct"]

Level = Literal["all", "changes", ""]


def always_ask(server: str, config: Any) -> Level:
    """How ``server`` is listed now; a setting that cannot be read counts as ``all``."""
    listed = getattr(config, "fleet_always_ask", None)
    if not isinstance(listed, dict):
        return "all"
    return listed.get(server, "")


def is_payment_server(server: str, config: Any) -> bool:
    """Whether the operator says that ``server`` moves money; unreadable counts as yes."""
    named = getattr(config, "fleet_payment_servers", None)
    return not isinstance(named, list) or server in named


def require_direct(server: str, level: str, *, direct: bool) -> None:
    """Refuse a call to a server of level ``all`` that a person does not make directly.

    Its answers can hold secrets, so they go to the person who asked and never into an agent
    run, a plan, a program or a tool task.
    """
    if direct or level != "all":
        return
    from arbora.api.invoke.pipeline import OperationRefused

    raise OperationRefused(
        "POLICY_DENIED",
        {
            "reason": DIRECT_CALL_REQUIRED,
            "connector": server,
            "next_step": "The operator lists this server as one that holds secrets. "
            "Call the tool directly yourself, not through an agent, plan or program.",
        },
    )
