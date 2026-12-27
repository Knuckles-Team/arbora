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
    "SECRETS_KEY",
    "SESSION_KEY",
    "ClientSide",
    "FolderNeeded",
    "folder_metadata",
    "folder_plan",
]

#: Where the durable item of a folder run keeps its session and its folder label. The
#: label is a path of a person: only the owner of the session reads it.
SESSION_KEY, FOLDER_KEY = "a2a_folder_session", "a2a_folder_label"
#: Stands on a run whose session had read a file with secrets before (R918.29.5).
SECRETS_KEY = "a2a_folder_secrets"  # sanitizer:ignore - the name of a metadata field, not a secret


class FolderNeeded(RuntimeError):
    """A run has the tools of a folder and no client that could serve them."""

    def __init__(self) -> None:
        super().__init__(
            "folder_needed: this agent works only in the folder of a person"
        )


class FolderStepsKept(Protocol):
    """Says what the history keeps of the steps in the folder."""

    def begun(
        self, call_id: str, tool: str, args: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """What is kept of a step; nothing when the call is no step in the folder."""

    def ended(self, call_id: str, text: str) -> tuple[str, str] | None:
        """What is kept of its answer, and how it ended."""


class ClientSide(Protocol):
    """What the host of a folder run binds to it."""

    #: The session of the person, and the folder as the person's machine names it.
    @property
    def session(self) -> str: ...

    @property
    def label(self) -> str: ...

    @property
    def after_secrets(self) -> bool: ...

    @property
    def steps(self) -> FolderStepsKept: ...

    async def show_question(self, approval_id: str, call: Mapping[str, Any]) -> None:
        """Show the person a call of the run that arbora holds for their decision."""

    def sending(
        self, call: Mapping[str, Any], reason: tuple[str, str, bool, bool]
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
    told = {SESSION_KEY: client.session, FOLDER_KEY: client.label}
    return told | _after_secrets(client)


def _after_secrets(client: ClientSide) -> dict[str, str]:
    return {SECRETS_KEY: "read"} if client.after_secrets else {}


def folder_plan(request: Any, plan: Any, client: ClientSide | None) -> Any:
    """``plan`` for a run in a client folder, or as it is for every other run."""
    if client is not None:
        return client.bound(request, plan)
    if not set(FOLDER_TOOLS).isdisjoint(plan.tool_names):
        raise FolderNeeded
    return plan
