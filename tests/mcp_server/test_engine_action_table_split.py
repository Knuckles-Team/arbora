"""The engine action table is split by service into data modules; the union is the whole table.

The split changes no behavior: the public index joins the parts in service order,
no service spans two parts, no action repeats, and every part stays under the module
size bound (ARBORA-FLEET-R130).
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest

from arbora.mcp_server.backing import _arbora_action_engine as index
from arbora.mcp_server.backing._arbora_action_engine import ENGINE_ACTIONS

pytestmark = pytest.mark.spec("ARBORA-FLEET-R130")

_BACKING = Path(index.__file__).parent
_PARTS = sorted(_BACKING.glob("_arbora_action_engine_part*.py"))


def _part(path: Path) -> tuple[dict[str, str | None], ...]:
    module = importlib.import_module(f"arbora.mcp_server.backing.{path.stem}")
    return tuple(
        getattr(
            module,
            f"ENGINE_PART_{path.stem.removeprefix('_arbora_action_engine_part')}",
        )
    )


def test_the_index_is_the_union_of_the_parts_in_order() -> None:
    assert _PARTS, "the engine table has data modules"
    joined = [action for path in _PARTS for action in _part(path)]
    assert list(ENGINE_ACTIONS) == joined


def test_no_action_repeats_and_no_service_spans_two_parts() -> None:
    names = [action["name"] for action in ENGINE_ACTIONS]
    assert len(names) == len(set(names))
    owner: dict[str, Path] = {}
    for path in _PARTS:
        for service in {str(action["tool"]) for action in _part(path)}:
            assert owner.setdefault(service, path) == path, service


def test_the_generator_would_write_exactly_these_parts() -> None:
    """A regeneration keeps the grouping: the part sizes follow the generator bound."""
    scripts = Path(__file__).resolve().parents[2] / "scripts" / "gen_arbora_manifest.py"
    if not scripts.is_file():
        pytest.skip("the generator ships with the source tree only")
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_arbora_manifest", scripts)
    assert spec is not None and spec.loader is not None
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    parts = generator._engine_parts([dict(action) for action in ENGINE_ACTIONS])
    assert [json.dumps(part, sort_keys=True) for part in parts] == [
        json.dumps([dict(a) for a in _part(path)], sort_keys=True) for path in _PARTS
    ]
