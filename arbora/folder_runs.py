"""A run whose tools work in the folder of a person, on that person's machine.

The host binds the client side to exactly the run that a person watches. It is never read
from a message, a record or an answer, and no run below inherits it
(ARBORA-ACP-R001.11.3).
"""

from __future__ import annotations

from typing import Any, Protocol

__all__ = ["FOLDER_TOOLS", "ClientSide", "FolderNeeded", "folder_plan"]

#: The tools of a folder run. The client does each step; arbora has none of them itself.
FOLDER_TOOLS = (
    "read_file",
    "list_files",
    "search_files",
    "edit_file",
    "write_file",
    "run_command",
)


class FolderNeeded(RuntimeError):
    """A run has the tools of a folder and no client that could serve them."""

    def __init__(self) -> None:
        super().__init__(
            "folder_needed: this agent works only in the folder of a person"
        )


class ClientSide(Protocol):
    """What the host of a folder run binds to it."""

    def bound(self, request: Any, plan: Any) -> Any:
        """``plan`` with the tools that the client serves, and no tool of arbora."""
        ...


def folder_plan(request: Any, plan: Any, client: ClientSide | None) -> Any:
    """``plan`` for a run in a client folder, or as it is for every other run."""
    if client is not None:
        return client.bound(request, plan)
    if not set(FOLDER_TOOLS).isdisjoint(plan.tool_names):
        raise FolderNeeded
    return plan
