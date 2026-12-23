"""Through which client a person decides (ARBORA-OPS-R918.27).

An agent can work under the login of the person who approves. What tells the two apart is
the client that the verified token was issued to: the person decides on a page of their own,
and the operator names the client of that page. The name is read from the token of the one
request that decides, so nothing that runs in the person's session carries it.
"""

from __future__ import annotations

from typing import Any

from arbora.access.approval_refusal import ApprovalRefusal

__all__ = [
    "APPROVAL_CLIENTS_SETTING",
    "approval_clients",
    "check_approval_clients",
    "way_refusal",
]

APPROVAL_CLIENTS_SETTING = "AUTH_APPROVAL_CLIENTS"
_NEXT = (
    "decide in a session with a fresh second factor, or name the client of your approval "
    f"page in {APPROVAL_CLIENTS_SETTING}"
)


def approval_clients(config: Any) -> frozenset[str]:
    """The clients through which a decision counts; an empty name is none."""
    return frozenset(name for name in config.auth_approval_clients if name.strip())


def check_approval_clients(config: Any) -> None:
    """Refuse the start with a name that can not be the page of a person.

    Raises:
        ValueError: a name is empty, or is a client that arbora itself uses.
    """
    from arbora.security.own_process import OwnProcess

    names = frozenset(config.auth_approval_clients)
    own = {config.oidc_client_id, *OwnProcess(config).clients()}
    if not all(name.strip() for name in names) or names & own:
        raise ValueError(
            f"{APPROVAL_CLIENTS_SETTING} names the client of a page where a person "
            "decides, never an empty name or a client of arbora itself"
        )


def way_refusal(
    clients: frozenset[str], client: str, *, fresh: bool, same_way: bool = False
) -> ApprovalRefusal | None:
    """Why what came through ``client`` does not count as a person's own act.

    ``fresh`` says that the session carried a fresh second factor, which always counts.
    ``same_way`` says that the person also asked for it, and not through another client or
    an agent run.
    """
    if fresh:
        return None
    if same_way:
        return ApprovalRefusal(
            "SELF_APPROVAL", "second_factor_too_old", "sign in again"
        )
    if client in clients:
        return None
    return ApprovalRefusal("APPROVAL_REQUIRED", "approval_client_unknown", _NEXT)
