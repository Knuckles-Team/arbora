"""What a client says at the start of a session, checked and never taken as a right."""

from __future__ import annotations

from typing import Any

import acp
from acp import schema

from .coding_session import ClientCapability, FolderKind
from .session_policy import AcpRefusal

__all__ = [
    "CLIENT_TOOLS",
    "declared",
    "folder_kind",
    "prompt_text",
    "refusal_error",
    "validate_session_options",
]


def validate_session_options(
    cwd: str, additional_directories: list[str] | None, mcp_servers: list[Any] | None
) -> None:
    if not cwd.startswith("/") or "\\" in cwd or "\x00" in cwd:
        raise acp.RequestError.invalid_params({"reason": "unsupported_workspace_path"})
    if mcp_servers or additional_directories:
        raise acp.RequestError.invalid_params(
            {"reason": "unsupported_session_capability"}
        )


def prompt_text(prompt: list[Any], max_bytes: int) -> str:
    if not prompt or any(
        not isinstance(part, schema.TextContentBlock) for part in prompt
    ):
        raise acp.RequestError.invalid_params({"reason": "text_prompt_required"})
    text = "\n".join(part.text for part in prompt)
    if len(text.encode()) > max_bytes:
        raise acp.RequestError.invalid_params({"reason": "prompt_limit"})
    return text


def refusal_error(refusal: AcpRefusal) -> acp.RequestError:
    """Every refusal reason is ACP error -32001 with ``data.reason`` and its setting (R001.6)."""
    said = {"setting": refusal.setting} if refusal.setting else {}
    return acp.RequestError(
        -32001, "Session refused", {"reason": refusal.reason.value, **said}
    )


_READ, _WRITE = ClientCapability.READ_TEXT_FILE, ClientCapability.WRITE_TEXT_FILE
CLIENT_TOOLS: tuple[tuple[str, frozenset[ClientCapability]], ...] = (
    ("read_file", frozenset({_READ})),
    ("list_files", frozenset({ClientCapability.LIST_FILES})),
    ("search_files", frozenset({ClientCapability.SEARCH_FILES})),
    ("edit_file", frozenset({_READ, _WRITE})),
    ("write_file", frozenset({_READ, _WRITE})),
    ("run_command", frozenset({ClientCapability.TERMINAL_CREATE})),
)


def declared(said: schema.ClientCapabilities | None) -> frozenset[ClientCapability]:
    """What the client says it can do; nothing of it is a permission."""
    if said is None:
        return frozenset()
    more = (said.field_meta or {}).get("arbora")
    files = isinstance(more, dict) and more.get("fileSearch") is True
    offered = {
        _READ: said.fs is not None and said.fs.read_text_file,
        _WRITE: said.fs is not None and said.fs.write_text_file,
        ClientCapability.TERMINAL_CREATE: said.terminal,
        ClientCapability.LIST_FILES: files,
        ClientCapability.SEARCH_FILES: files,
    }
    return frozenset(capability for capability, there in offered.items() if there)


def wants_folder_only(said: Any) -> bool:
    """Whether the person wants this session without the connectors and the graph."""
    only = said.get("folderOnly", False) if isinstance(said, dict) else False
    if not isinstance(only, bool):
        raise acp.RequestError.invalid_params({"reason": "folder_only_is_yes_or_no"})
    return only


def place_of(said: Any) -> str:
    """The name that a client has for where its person works; it says nothing to arbora."""
    place = said.get("place", "") if isinstance(said, dict) else ""
    if not (isinstance(place, str) and len(place) <= 128 and place.isascii()):
        raise acp.RequestError.invalid_params({"reason": "place_is_a_short_text"})
    return place


def model_of(said: Any) -> str:
    """The model that the person chose for this turn; arbora checks it at the start."""
    model = said.get("model", "") if isinstance(said, dict) else ""
    if not (isinstance(model, str) and len(model) <= 512):
        raise acp.RequestError.invalid_params({"reason": "model_is_a_name"})
    return model


def folder_kind(said: Any) -> FolderKind:
    """The kind of folder that a client names; without a word it is one of the server."""
    kind = said.get("folder", "server") if isinstance(said, dict) else "server"
    if kind not in tuple(FolderKind):
        raise acp.RequestError.invalid_params({"reason": "unknown_folder_kind"})
    return FolderKind(kind)
