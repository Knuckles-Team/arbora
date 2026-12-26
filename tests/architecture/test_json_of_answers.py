"""No code of arbora writes an unknown object as a line of text (ARBORA-HOST-R001.8)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import arbora

ROOT = Path(arbora.__file__).parent


def _turns_objects_into_text(call: ast.AST) -> bool:
    """``json.dump(s)(…, default=str)``, also with ``repr``."""
    return (
        isinstance(call, ast.Call)
        and ast.unparse(call.func).endswith(("dumps", "dump"))
        and any(
            word.arg == "default" and ast.unparse(word.value) in ("str", "repr")
            for word in call.keywords
        )
    )


@pytest.mark.spec("ARBORA-HOST-R001.8")
def test_an_unknown_object_never_becomes_text() -> None:
    found = [
        f"{path.relative_to(ROOT)}:{getattr(node, 'lineno', 0)}"
        for path in ROOT.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if _turns_objects_into_text(node)
    ]
    assert found == []
