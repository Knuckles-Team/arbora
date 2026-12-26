"""The door of a test that counts no places: it hands the model out as it is."""

from __future__ import annotations

from typing import Any


def bare_model(_model_id: str, model: Any, _price: Any = None) -> Any:
    return model
