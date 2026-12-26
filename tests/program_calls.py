"""What a scripted model sends to use a tool: a program with one call (ARBORA-PTE-R007.2)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from pydantic_ai.messages import ToolCallPart
from pydantic_ai.models.function import DeltaToolCall

from tests._boot_model import PROGRAM, code_of

__all__ = ["PROGRAM", "code_of", "delta", "function", "part"]


def _program(tool: str, arguments: Mapping[str, Any]) -> str:
    return json.dumps({"code": code_of(tool, arguments)})


def part(tool: str, arguments: Mapping[str, Any], **more: Any) -> ToolCallPart:
    """The call of a model in this process."""
    return ToolCallPart(PROGRAM, {"code": code_of(tool, arguments)}, **more)


def delta(tool: str, arguments: Mapping[str, Any]) -> DeltaToolCall:
    """The same in a stream."""
    return DeltaToolCall(name=PROGRAM, json_args=_program(tool, arguments))


def function(tool: str, arguments: Mapping[str, Any]) -> dict[str, str]:
    """The same from a model behind HTTP."""
    return {"name": PROGRAM, "arguments": _program(tool, arguments)}
