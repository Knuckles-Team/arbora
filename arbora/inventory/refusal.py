"""The typed refusal of the inventory build; the served handler maps it to ``OperationRefused``."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = ["InventoryRefused"]


class InventoryRefused(Exception):
    """A refusal with an ``ArboraErrorCode`` name and a detail that carries no value."""

    def __init__(self, code: str, details: Mapping[str, Any] | None = None) -> None:
        self.code = code
        self.details = dict(details or {})
        super().__init__(code)
