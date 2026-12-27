"""Each call on a port of the invoke services has a target (ARBORA-HOST-R055).

Many modules hold the services as ``Any``, and the type checker sees nothing behind that.
This test reads the source instead: ``services.<port>.<name>`` must name something that the
class of the port has, whatever the annotation of ``services`` says.
"""

from __future__ import annotations

import ast
import inspect
import textwrap
import types
import typing
from pathlib import Path

import pytest

import arbora
from arbora.api.invoke.pipeline_services import InvokeServices
from arbora.api.invoke.plan import EgPlanStore
from arbora.core.settings import ArboraConfig

pytestmark = pytest.mark.spec("ARBORA-HOST-R055")

ROOT = Path(arbora.__file__).parent
HOLDERS = {"services", "_services"}
#: The class that the host composes, where the declared type says less or reads by name.
COMPOSED = {"plans": (EgPlanStore,), "config": (ArboraConfig,)}


def _classes(hint: object) -> tuple[type, ...]:
    """The classes of a declared type; none for ``Any`` and for a callable."""
    if isinstance(hint, types.UnionType) or typing.get_origin(hint) is typing.Union:
        return tuple(k for part in typing.get_args(hint) for k in _classes(part))
    return (hint,) if inspect.isclass(hint) and hint is not types.NoneType else ()


def _ports() -> dict[str, tuple[type, ...]]:
    hints = typing.get_type_hints(InvokeServices)
    declared = {name: _classes(hint) for name, hint in hints.items()}
    return {
        name: COMPOSED.get(name, found) for name, found in declared.items() if found
    }


def _last_name(node: ast.expr) -> str:
    return getattr(node, "attr", getattr(node, "id", ""))


def _uses(source: str) -> list[tuple[str, str, int]]:
    """Each ``services.<port>.<name>`` in ``source`` with its line."""
    return [
        (node.value.attr, node.attr, node.lineno)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Attribute)
        and _last_name(node.value.value) in HOLDERS
    ]


def _set_on_self(owner: type) -> set[str]:
    """The attributes that the methods of ``owner`` set on the instance."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(owner)))
    return {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.ctx, ast.Store)
        and _last_name(node.value) == "self"
    }


def _has(owner: type, name: str) -> bool:
    return (
        hasattr(owner, name)
        or name in typing.get_type_hints(owner)
        or name in _set_on_self(owner)
    )


def _missing(source: str) -> list[str]:
    ports = _ports()
    return [
        f"{line}: {owner.__name__} has no {name}"
        for port, name, line in _uses(source)
        for owner in ports.get(port, ())
        if not _has(owner, name)
    ]


def test_each_call_on_a_port_of_the_services_has_a_target() -> None:
    found = {
        path.relative_to(ROOT).as_posix(): missing
        for path in sorted(ROOT.rglob("*.py"))
        if (missing := _missing(path.read_text(encoding="utf-8")))
    }
    assert found == {}


def test_the_reader_sees_a_call_without_a_target() -> None:
    source = "async def ask(self):\n    return await self._services.plans.no_such()\n"
    assert _missing(source) == ["2: EgPlanStore has no no_such"]
    assert _missing("services.registry.get('x')\nother.plans.no_such()\n") == []
