"""The engine knows every kind of work item that arbora submits (ARBORA-FLEET-R015).

The engine admits a closed list of kinds. The scan finds the kinds in arbora's own source, so
a new one is asked for here and not first at a real start.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest
from medulla.client import EngineResponseError

import arbora
from arbora import work_items
from arbora.messaging import host_ports, lease
from arbora.security import anonymous
from tests.security.test_anonymous_mode import local_mode as local_mode
from tests.test_served_engine_native_labels import native_engine as native_engine

pytestmark = [pytest.mark.real_boot, pytest.mark.spec("ARBORA-FLEET-R015")]

_SOURCE = Path(arbora.__file__).parent
_SUBMIT = "submit_work_item_atomic"
#: The fields by which a hand-made request to submit an item is known.
_REQUEST = {"work_item_id", "command_digest", "kind"}


def _texts(path: Path, kind: ast.expr) -> list[str]:
    """What ``kind`` can stand for: a constant, or for a parameter each of the module's."""
    if isinstance(kind, ast.Constant):
        return [str(kind.value)]
    module = ".".join(("arbora", *path.relative_to(_SOURCE).with_suffix("").parts))
    known = vars(importlib.import_module(module))
    named = ast.unparse(kind)
    if named in known:
        return [str(known[named])]
    found = [str(known[name]) for name in known if name.endswith("KIND")]
    assert found, f"{path}:{kind.lineno} submits a kind that no constant names"
    return found


def _named_in_a_call(node: ast.Call) -> list[ast.expr]:
    """The kind of a call of the submitter, which may also be handed to another call."""
    used = {*ast.walk(node.func), *node.args}
    names = {getattr(n, "attr", "") for n in used} | {
        getattr(n, "id", "") for n in used
    }
    if _SUBMIT not in names:
        return []
    return [word.value for word in node.keywords if word.arg == "kind"]


def _named_in_a_request(node: ast.Dict) -> list[ast.expr]:
    """The kind of a whole request that is written out."""
    pairs = zip(node.keys, node.values, strict=True)
    fields = {k.value: v for k, v in pairs if isinstance(k, ast.Constant)}
    return [fields["kind"]] if fields.keys() >= _REQUEST else []


def _kinds(node: ast.AST) -> list[ast.expr]:
    """The expression of the kind, when ``node`` submits an item."""
    if isinstance(node, ast.Call):
        return _named_in_a_call(node)
    return _named_in_a_request(node) if isinstance(node, ast.Dict) else []


def _submitted() -> dict[str, str]:
    """Each kind that arbora submits, with the place that names it."""
    found: dict[str, str] = {}
    for path in sorted(_SOURCE.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            for kind in _kinds(node):
                # The one shared door passes on what its caller named.
                if path.name != "work_items.py":
                    place = f"{path.relative_to(_SOURCE)}:{kind.lineno}"
                    found |= dict.fromkeys(_texts(path, kind), place)
    return found


def _refusal(engine: object, kind: str) -> str:
    try:
        work_items.submit_work_item_atomic(
            engine, kind=kind, idempotency_key=f"word:{kind}"
        )
    except EngineResponseError as refused:
        return str(refused)
    return ""


def test_the_engine_admits_every_kind_that_arbora_submits(native_engine) -> None:
    engine, _session = native_engine
    assert "WORK_ITEM_KIND_UNKNOWN" in _refusal(engine, "no_such_kind")
    kinds = _submitted()
    assert len(kinds) > 8, kinds
    refused = {
        f"{kind} ({place})": said
        for kind, place in kinds.items()
        if (said := _refusal(engine, kind))
    }
    assert not refused


@pytest.mark.spec("ARBORA-MESSAGING-R800.1000")
def test_the_engine_gives_the_intake_of_a_chat_to_one_process(
    native_engine, monkeypatch
) -> None:
    engine, _session = native_engine
    session = anonymous.session()
    monkeypatch.setattr(host_ports, "_ports", host_ports.MessagingHostPorts())
    host_ports.bind_host_ports(work_context=work_items.session_request_context)
    monkeypatch.setattr(lease, "_identity_digest", lambda _platform: "identity")
    held = lease.acquire_intake_lease(engine, "telegram", session)
    assert held is not None
    assert lease.acquire_intake_lease(engine, "telegram", session) is None
    lease._release_intake_lease(engine, held)
    assert lease.acquire_intake_lease(engine, "telegram", session) is not None
