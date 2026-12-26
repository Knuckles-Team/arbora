"""A run whose tools work in the folder of a person, on that person's machine.

The host binds the client side to exactly the run that a person watches. It is never read
from a message, a record or an answer, and no run below inherits it
(ARBORA-ACP-R001.11.3).
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

from arbora.builtin_agents.catalog import FOLDER_TOOLS

__all__ = [
    "FOLDER_KEY",
    "SESSION_KEY",
    "ClientSide",
    "FolderNeeded",
    "folder_metadata",
    "folder_plan",
]

#: Where the durable item of a folder run keeps its session and its folder label. The
#: label is a path of a person: only the owner of the session reads it.
SESSION_KEY, FOLDER_KEY = "a2a_folder_session", "a2a_folder_label"


class FolderNeeded(RuntimeError):
    """A run has the tools of a folder and no client that could serve them."""

    def __init__(self) -> None:
        super().__init__(
            "folder_needed: this agent works only in the folder of a person"
        )


class ClientSide(Protocol):
    """What the host of a folder run binds to it."""

    #: The session of the person, and the folder as the person's machine names it.
    @property
    def session(self) -> str: ...

    @property
    def label(self) -> str: ...

    async def show_question(self, approval_id: str, call: Mapping[str, Any]) -> None:
        """Show the person a call of the run that arbora holds for their decision."""

    def sending(
        self, call: Mapping[str, Any], reason: tuple[str, str]
    ) -> AbstractAsyncContextManager[bool]:
        """Whether the person lets this call of the run leave; around the call itself."""
        ...

    def bound(self, request: Any, plan: Any) -> Any:
        """``plan`` with the tools that the client serves beside those of arbora."""
        ...


def folder_metadata(client: ClientSide | None) -> dict[str, str]:
    """What the durable item of a folder run says about it; never the client itself."""
    if client is None:
        return {}
    return {SESSION_KEY: client.session, FOLDER_KEY: client.label}


def folder_plan(request: Any, plan: Any, client: ClientSide | None) -> Any:
    """``plan`` for a run in a client folder, or as it is for every other run."""
    if client is not None:
        return client.bound(request, plan)
    if not set(FOLDER_TOOLS).isdisjoint(plan.tool_names):
        raise FolderNeeded
    return plan
