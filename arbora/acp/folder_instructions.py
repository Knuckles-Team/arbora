"""What a model has to know to work in the folder of a person."""

from __future__ import annotations

import json
from importlib import resources

__all__ = ["folder_instructions"]


def folder_instructions(folder: str) -> str:
    """The shipped instructions of the coding agent, with the folder of this session."""
    shipped = resources.files("arbora") / "prompts" / "builtin-folder-coder.json"
    said = json.loads(shipped.read_text())["instructions"]["core_directive"]
    return (
        f"{said} The folder is {folder}. Read AGENTS.md first when the folder has one."
    )
