"""Arbora uses only public names of the connector SDK (ARBORA-HOST-R001).

A private name changes without notice, and then no connector can be onboarded. The check
has no list of exceptions: a name that is needed becomes public in the SDK first.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.spec("ARBORA-HOST-R001")

ROOT = Path(__file__).resolve().parents[2]
SDK = "scion_sdk"


def _of_sdk(name: str) -> bool:
    return name.replace(":", ".").split(".")[0] == SDK


def _private(name: str) -> bool:
    parts = name.replace(":", ".").split(".")
    return any(p.startswith("_") and not p.startswith("__") for p in parts)


def _sdk_aliases(node: ast.AST) -> list[tuple[str, ast.alias]]:
    """The prefix and the alias of each part of the SDK that a statement imports."""
    if isinstance(node, ast.ImportFrom) and _of_sdk(node.module or ""):
        return [(f"{node.module}.", alias) for alias in node.names]
    if isinstance(node, ast.Import):
        return [("", alias) for alias in node.names if _of_sdk(alias.name)]
    return []


def _bound(prefix: str, alias: ast.alias) -> tuple[str, str]:
    """The name that an import binds in the file, with what it stands for."""
    if prefix or alias.asname:
        return alias.asname or alias.name, f"{prefix}{alias.name}"
    return SDK, SDK


def _dotted(node: ast.AST) -> str:
    """``a.b.c`` for a chain of attributes on a name, else an empty text."""
    if isinstance(node, ast.Attribute):
        owner = _dotted(node.value)
        return f"{owner}.{node.attr}" if owner else ""
    return node.id if isinstance(node, ast.Name) else ""


def _of_getattr(node: ast.Call) -> str:
    """``module.name`` for ``getattr(module, "name")``, else an empty text."""
    if _dotted(node.func) != "getattr" or len(node.args) < 2:
        return ""
    owner, name = node.args[:2]
    literal = isinstance(name, ast.Constant) and isinstance(name.value, str)
    return f"{_dotted(owner)}.{name.value}" if literal else ""


def _used(node: ast.AST) -> str:
    """The dotted name that an expression reaches: by attribute, getattr or as text."""
    if isinstance(node, ast.Attribute):
        return _dotted(node)
    if isinstance(node, ast.Call):
        return _of_getattr(node)
    text = node.value if isinstance(node, ast.Constant) else None
    return text if isinstance(text, str) and " " not in text else ""


def _full(used: str, bound: dict[str, str]) -> str:
    first, dot, rest = used.partition(".")
    return f"{bound.get(first, first)}{dot}{rest}"


def private_uses(source: str) -> list[tuple[int, str]]:
    """The line and the full name of each private SDK name that the source uses."""
    nodes = list(ast.walk(ast.parse(source)))
    imports = [(node, *found) for node in nodes for found in _sdk_aliases(node)]
    bound = dict(_bound(prefix, alias) for _, prefix, alias in imports)
    names = [(n.lineno, f"{prefix}{alias.name}") for n, prefix, alias in imports]
    names += [
        (node.lineno, _full(_used(node), bound))
        for node in nodes
        if isinstance(node, ast.expr)
    ]
    return sorted(
        {(at, name) for at, name in names if _of_sdk(name) and _private(name)}
    )


@pytest.mark.parametrize(
    "source",
    [
        "from scion_sdk.config import _reader",
        "from scion_sdk._inner import reader",
        "import scion_sdk._inner",
        "import scion_sdk.config\nscion_sdk.config._reader()",
        "from scion_sdk import config\nconfig._reader()",
        "from scion_sdk import config\ngetattr(config, '_reader')",
        "import importlib\nimportlib.import_module('scion_sdk._inner')",
        "patch('scion_sdk.config._reader')",
    ],
)
def test_each_way_to_a_private_name_is_found(source: str) -> None:
    assert private_uses(source)


def test_public_names_and_other_private_names_pass() -> None:
    source = (
        "from scion_sdk.config import read_document\n"
        "from scion_sdk import config, __version__\n"
        "config.read_document(self._path)\n"
        "from arbora.core import _own\n"
    )
    assert private_uses(source) == []


@pytest.mark.parametrize("folder", ["arbora", "tests", "scripts"])
def test_no_private_name_of_the_sdk_is_used(folder: str) -> None:
    this = Path(__file__).resolve()
    files = [path for path in (ROOT / folder).rglob("*.py") if path != this]
    assert files, "the check looked at nothing"
    found = [
        f"{path.relative_to(ROOT)}:{line} {name}"
        for path in files
        if SDK in (source := path.read_text(encoding="utf-8"))
        for line, name in private_uses(source)
    ]
    assert found == []
