"""What a refusal of the run sandbox tells the caller (ARBORA-PTE-R006)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

__all__ = ["sandbox_details"]

_SANDBOX_DETAIL = re.compile(r"[^/~\\\x00-\x1f]{1,200}")


def sandbox_details(
    details: Mapping[str, Any], layers: list[str] | None
) -> dict[str, Any]:
    """The missing isolation layers and the sandbox's own line.

    The operation has taken paths and tokens out of the line; a line that still holds
    a path is dropped here.
    """
    projected: dict[str, Any] = {} if layers is None else {"layers": layers}
    line = details.get("sandbox_detail")
    if isinstance(line, str) and _SANDBOX_DETAIL.fullmatch(line):
        projected["sandbox_detail"] = line
    return projected
