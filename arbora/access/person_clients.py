"""Through which programs a person starts an agent without a preview (ARBORA-OPS-R867.11).

A coding tool that a person signed in carries the person's token too, but a model writes its
calls. What tells it apart is the client that the provider put into the signed token. The web
client that arbora is configured with always counts. So do the terminal and the desktop
program where arbora itself declares their clients at the provider and so keeps password
grants, service accounts and the implicit flow away from them. The operator names the others.
"""

from __future__ import annotations

from typing import Any

from arbora.core.environment import read_env
from arbora.core.harness_profiles import PROGRAM_CLIENTS

__all__ = ["PERSON_CLIENTS_SETTING", "check_person_clients", "person_clients"]

PERSON_CLIENTS_SETTING = "AUTH_PERSON_CLIENTS"


def person_clients(config: Any) -> frozenset[str]:
    """The clients in which a person writes the message; an empty name is none."""
    web = str(read_env("WEBUI_OIDC_CLIENT_ID") or "")
    declared = tuple(PROGRAM_CLIENTS) * bool(
        read_env("ARBORA_IDENTITY_CLIENT_CONTRACT")
    )
    names = (web, *declared, *config.auth_person_clients)
    return frozenset(name.strip() for name in names if name.strip())


def check_person_clients(config: Any) -> None:
    """Refuse the start when the setting names a client that arbora itself uses.

    Raises:
        ValueError: a name is empty, or is a client of arbora.
    """
    from arbora.security.own_process import OwnProcess

    names = {name.strip() for name in config.auth_person_clients}
    if "" in names or names & OwnProcess(config).clients():
        raise ValueError(
            f"{PERSON_CLIENTS_SETTING} names the client of a program in which a person "
            "writes the message, never an empty name or a client of arbora itself"
        )
