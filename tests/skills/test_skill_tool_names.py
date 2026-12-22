"""A packaged text names only what the served door offers (ARBORA-HOST-R047.4).

The names come from the program: the internal tool table says which names no process
serves, and the registry says which operations exist.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import arbora
from arbora.api.ops.registry_factory import get_registry
from arbora.mcp_server.backing.tool_specs import INTENT_VERBS, TOOL_SPECS_BY_NAME

ROOT = Path(arbora.__file__).parent
TEXTS = sorted(
    path
    for folder in ("skills", "builtin_agents", "usecase")
    for path in (ROOT / folder).rglob("*")
    if path.suffix in {".md", ".yaml", ".yml", ".json"}
)
INTERNAL = sorted(set(TOOL_SPECS_BY_NAME) - set(INTENT_VERBS))
#: A name in code marks or in a call; a setting of the same name is ``name: value``.
_INTERNAL = re.compile(rf"(?<![\w./-])(?:{'|'.join(INTERNAL)})(?![\w/:-])")
_NAMED = re.compile(r"`([a-z_]+(?:\.[A-Za-z_]+)+)`")


def _name(path: Path) -> str:
    return str(path.relative_to(ROOT))


@pytest.mark.spec("ARBORA-HOST-R047.4")
@pytest.mark.parametrize("path", TEXTS, ids=_name)
def test_a_packaged_text_names_no_internal_tool(path: Path) -> None:
    assert _INTERNAL.findall(path.read_text(encoding="utf-8")) == []


@pytest.mark.spec("ARBORA-HOST-R047.4")
def test_each_operation_that_a_skill_names_is_offered() -> None:
    offered = {op.id for op in get_registry()}
    families = {op_id.split(".")[0] for op_id in offered}
    # A text that teaches ``find(op=...)`` names operations; others name chart settings.
    teaching = [
        path for path in TEXTS if "find(op=" in path.read_text(encoding="utf-8")
    ]
    assert len(teaching) >= 9
    unknown = {
        (_name(path), name)
        for path in teaching
        for name in _NAMED.findall(path.read_text(encoding="utf-8"))
        if name.split(".")[0] in families and name not in offered
    }
    assert unknown == set()
