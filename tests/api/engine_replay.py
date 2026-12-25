"""How the engine treats a repeated key, for the doubles of its leases."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from uuid import uuid4

__all__ = ["Replays"]


class Replays:
    """The first answer of each key.

    The engine gives it again to the same request, also when somebody else sends it, and
    refuses another request under that key. Nothing is compared a second time.
    """

    def __init__(self) -> None:
        self._kept: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}

    def answer(
        self, request: Mapping[str, Any], make: Callable[[], dict[str, Any]]
    ) -> dict[str, Any]:
        asked = dict(request)
        # The client of the engine makes a new key when the caller gives none.
        key = str(asked.get("idempotency_key") or uuid4().hex)
        if key not in self._kept:
            self._kept[key] = (asked, make())
        before, said = self._kept[key]
        if before != asked:
            raise ValueError("IDEMPOTENCY_CONFLICT")
        return dict(said)
