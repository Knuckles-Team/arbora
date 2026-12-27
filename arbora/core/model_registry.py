"""The model registry: the configured model endpoints and their declared settings.

``MODEL_REGISTRY_PATH`` names a JSON or YAML file; without it the ``CHAT_MODELS`` list is
the registry. An endpoint entry may carry a ``capacity`` section: the bounds the engine
decides the endpoint's concurrency inside (ARBORA-CAPACITY-R752). Its ``price`` section says
what a million input and output tokens cost (ARBORA-A2A-R043.4). ``name``, ``provider`` and
``readers`` tell a person which models they can choose (ARBORA-A2A-R016.6).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from arbora.core.settings import RuntimeConfig
from arbora.core.tree_budget import ModelPrice

__all__ = [
    "longest_wait_seconds",
    "model_entries",
    "model_entry",
    "model_price",
    "model_registry",
    "slow_after_seconds",
    "wait_seconds",
]

#: How long a request waits for a place unless the registry entry says ``wait_seconds``.
WAIT_SECONDS = 3600.0


def _list_of(raw: Any) -> list[Any]:
    """The ``CHAT_MODELS`` value as a list; a malformed value is the empty list."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else []
        except ValueError:
            return []
    return raw if isinstance(raw, list) else []


def _chat_entry(entry: Mapping[str, Any], model_id: str) -> dict[str, Any]:
    """One registry entry of a ``CHAT_MODELS`` item; the capacity section travels along."""
    built: dict[str, Any] = {
        "base_url": str(entry["base_url"]),
        "model": str(entry.get("model") or model_id),
        "api_key_env": str(entry.get("api_key_env") or "OPENAI_API_KEY"),
    }
    if isinstance(entry.get("capacity"), Mapping):
        built["capacity"] = dict(entry["capacity"])
    return {**built, **_told_of(entry)}


#: What an entry says about its model; a wrong value is refused when the library is read.
_TOLD = ("price", "name", "provider", "readers")


def _told_of(entry: Mapping[str, Any]) -> dict[str, Any]:
    return {field: entry[field] for field in _TOLD if entry.get(field) is not None}


def _chat_models_registry(raw: Any) -> dict[str, Any]:
    """The registry shape of the configured ``CHAT_MODELS`` list, or ``{}``.

    ``CHAT_MODELS`` (config.json) is the deployment's model registry: a list of
    ``{"id", "base_url", "provider", ...}`` entries. The first entry is the
    default; ``api_key_env`` defaults to ``OPENAI_API_KEY``.
    """
    models: dict[str, Any] = {}
    for entry in _list_of(raw):
        model_id = (
            str(entry.get("id") or "").strip() if isinstance(entry, Mapping) else ""
        )
        if model_id and entry.get("base_url"):
            models.setdefault(model_id, _chat_entry(entry, model_id))
    return {"default": next(iter(models)), "models": models} if models else {}


def model_registry(config: RuntimeConfig) -> dict[str, Any]:
    """The model registry: ``MODEL_REGISTRY_PATH``, else ``CHAT_MODELS``, else ``{}``.

    Shape: ``{"default": "<model id>", "models": {"<model id>": {"base_url":
    ..., "model": ..., "api_key_env": ..., "capacity": {...}}}}`` in JSON or YAML.
    """
    path = str(config.model_registry_path or "").strip()
    if not path:
        return _chat_models_registry(getattr(config, "chat_models", None))
    text = Path(path).expanduser().read_text(encoding="utf-8")
    if path.endswith((".yaml", ".yml")):
        import yaml

        document = yaml.safe_load(text)
    else:
        document = json.loads(text)
    return document if isinstance(document, dict) else {}


def model_entries(config: RuntimeConfig) -> Mapping[str, Mapping[str, Any]]:
    """Every configured model endpoint of the registry, by model id."""
    models = model_registry(config).get("models") or {}
    return {k: v for k, v in models.items() if isinstance(v, Mapping)}


def model_entry(model_id: str, *, config: RuntimeConfig) -> Mapping[str, Any] | None:
    """The registry entry of ``model_id``, or ``None`` when it names no registry endpoint."""
    return model_entries(config).get(model_id)


def wait_seconds(entry: Mapping[str, Any] | None) -> float:
    """How long a request waits for a place of this model (ARBORA-CAPACITY-R752.4)."""
    capacity = (entry or {}).get("capacity") or {}
    return float(capacity.get("wait_seconds") or WAIT_SECONDS)


def slow_after_seconds(entry: Mapping[str, Any] | None) -> float | None:
    """From when on an answer of this model counts as slow; ``None`` when nobody said it.

    Only the operator knows how long a good answer of a model takes
    (ARBORA-CAPACITY-R752.9).
    """
    named = ((entry or {}).get("capacity") or {}).get("slow_after_seconds")
    return None if named is None else float(named)


def model_price(entry: Mapping[str, Any] | None) -> ModelPrice | None:
    """What this model costs; ``None`` when the operator did not say it."""
    named = (entry or {}).get("price")
    return None if named is None else ModelPrice.model_validate(named)


def longest_wait_seconds(config: RuntimeConfig) -> float:
    """The longest wait for a place that any configured model allows."""
    return max((WAIT_SECONDS, *map(wait_seconds, model_entries(config).values())))
