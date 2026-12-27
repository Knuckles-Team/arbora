"""The use cases that this host serves, known once its fleet is there."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any


class LateUseCases:
    """The served use cases; bound once the catalogue is loaded and the fleet is there."""

    def __init__(self) -> None:
        self._served: Callable[[], Iterable[Any]] | None = None

    def bind(self, served: Callable[[], Iterable[Any]]) -> None:
        self._served = served

    def cases(self) -> tuple[Any, ...]:
        return () if self._served is None else tuple(self._served())
