"""Which models of the registry are open to whom (ARBORA-A2A-R016.6, ARBORA-OPS-R878)."""

from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

from arbora.api.domain.ingest.source_readers import checked_readers, entries_of
from arbora.core.model_registry import model_entries, model_price, model_registry
from arbora.core.settings import RuntimeConfig
from arbora.security import anonymous

__all__ = ["default_model", "model_readers", "models_for", "shown_model"]


def model_readers(entry: Mapping[str, Any]) -> tuple[str, ...]:
    """Who may choose this model; empty for everybody who may start a run.

    Raises:
        ValueError: the list names nobody, or an entry has an unknown form.
    """
    named = entry.get("readers")
    if named is None:
        return ()
    if isinstance(named, str) or not all(isinstance(one, str) for one in named):
        raise ValueError("readers of a model is a list of texts")
    return checked_readers(named)


def _names_of(session: Any) -> frozenset[str]:
    """The entries of a list of readers that name the person of this session."""
    known = getattr(getattr(session, "actor", None), "person_id", "")
    return entries_of(SimpleNamespace(session=session, principal=known)) - {""}


def models_for(
    session: Any, config: RuntimeConfig, *, own_process: bool = False
) -> dict[str, Mapping[str, Any]]:
    """The models that this caller may choose, by id, in the order of the registry."""
    entries = model_entries(config)
    if own_process or anonymous.enabled():
        return dict(entries)
    names = _names_of(session)

    def may_use(entry: Mapping[str, Any]) -> bool:
        readers = model_readers(entry)
        return not readers or not names.isdisjoint(readers)

    return {name: entry for name, entry in entries.items() if may_use(entry)}


def shown_model(name: str, entry: Mapping[str, Any], default: str) -> dict[str, Any]:
    """One model as a person reads it; never its address, its key or its readers."""
    price = model_price(entry)
    return {
        "id": name,
        "display_name": str(entry.get("display_name") or entry.get("name") or name),
        "provider": str(entry.get("provider") or ""),
        "default": name == default,
        "price": None if price is None else price.model_dump(mode="json"),
    }


def default_model(config: RuntimeConfig) -> str:
    """The model of a run for which nobody chose one."""
    return str(model_registry(config).get("default") or "").strip()
