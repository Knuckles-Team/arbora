"""Generic engine writes do not reach state that arbora acts on (ARBORA-OPS-R918.19)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import arbora
from arbora.api.invoke.owned_namespaces import (
    OWNED_NAMESPACES,
    WRITES,
    refuse_owned_namespace,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.registry_factory import get_registry

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.19")
ROOT = Path(arbora.__file__).parent


@pytest.mark.parametrize("method", sorted(WRITES))
def test_a_generic_write_to_an_owned_namespace_refuses_before_the_engine(
    method: str,
) -> None:
    with pytest.raises(OperationRefused) as refused:
        refuse_owned_namespace(method, {"namespace": "approval.expected", "key": "k"})
    assert refused.value.code == "POLICY_DENIED"
    assert refused.value.details["reason"] == "namespace_reserved"
    refuse_owned_namespace(method, {"namespace": "my-notes", "key": "k"})


def test_reads_stay_open() -> None:
    refuse_owned_namespace("KvGet", {"namespace": "preferences", "key": "k"})


def _assigned_text(node: ast.stmt) -> tuple[str, str]:
    """``(name, text)`` of a module constant; two empty texts for every other statement."""
    match node:
        case (
            ast.Assign(targets=[ast.Name(id=name), *_], value=ast.Constant(value=text))
            | ast.AnnAssign(target=ast.Name(id=name), value=ast.Constant(value=text))
        ) if isinstance(text, str):
            return name, text
    return "", ""


def _namespace_constants() -> dict[str, str]:
    """Every module constant of the package that names a namespace, by its file."""
    return {
        f"{path.relative_to(ROOT)}:{name}": text
        for path in sorted(ROOT.rglob("*.py"))
        for name, text in map(
            _assigned_text, ast.parse(path.read_text(encoding="utf-8")).body
        )
        if name.endswith("NAMESPACE")
    }


def test_every_namespace_constant_is_owned() -> None:
    constants = {
        where: name
        for where, name in _namespace_constants().items()
        if not name.startswith("https://")  # an ontology IRI stores nothing
    }
    assert {w: n for w, n in constants.items() if n not in OWNED_NAMESPACES} == {}
    assert OWNED_NAMESPACES - set(constants.values()) == set()


def test_control_lease_writes_are_not_served() -> None:
    served = {op.id for op in get_registry()}
    assert "eg.coordination.GetControlLease" in served
    for method in ("IssueControlLease", "TransitionControlLease"):
        assert f"eg.coordination.{method}" not in served


def test_the_kept_conversation_of_a_run_is_not_served() -> None:
    served = {op.id for op in get_registry()}
    assert "eg.coordination.GetControlLease" in served
    for method in ("GetRunCheckpoint", "PublishRunCheckpoint"):
        assert f"eg.coordination.{method}" not in served
